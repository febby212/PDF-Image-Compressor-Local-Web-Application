import logging
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

import config

logger = logging.getLogger(__name__)


def build_compressed_filename(original_filename: str) -> str:
    """Sanitize original filename and append _compressed.pdf."""
    name = Path(original_filename or "document.pdf").name
    stem = Path(name).stem
    # Remove unsafe characters while keeping readable names
    safe_stem = re.sub(r"[^\w\-. ]+", "_", stem).strip(" ._")
    if not safe_stem:
        safe_stem = "document"
    if safe_stem.lower().endswith("_compressed"):
        return f"{safe_stem}.pdf"
    return f"{safe_stem}_compressed.pdf"


@dataclass
class UploadedFileRecord:
    file_id: str
    original_filename: str
    compressed_filename: str
    stored_path: Path
    size_bytes: int
    page_count: int
    image_count: int
    has_text: bool
    created_at: float = field(default_factory=time.time)


@dataclass
class CompressionJob:
    job_id: str
    file_id: str
    target_bytes: int
    status: str = "queued"
    progress: int = 0
    message: str = "Queued for compression..."
    current_attempt: int = 0
    total_attempts: int = 0
    current_level: str = ""
    output_path: Optional[Path] = None
    temp_dir: Optional[Path] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class FileManager:
    """Thread-safe manager for uploaded PDFs, job state, and temporary file cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._files: Dict[str, UploadedFileRecord] = {}
        self._jobs: Dict[str, CompressionJob] = {}
        self._stop_event = threading.Event()
        self._cleanup_thread: Optional[threading.Thread] = None
        self.ensure_directories()

    def ensure_directories(self) -> None:
        for directory in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.TEMP_DIR):
            directory.mkdir(parents=True, exist_ok=True)

    def start_background_cleanup(self) -> None:
        if self._cleanup_thread and self._cleanup_thread.is_alive():
            return

        def _loop() -> None:
            while not self._stop_event.wait(config.CLEANUP_INTERVAL_SECONDS):
                try:
                    self.cleanup_expired()
                except Exception as exc:
                    logger.warning("Periodic cleanup encountered an error: %s", exc)

        self._cleanup_thread = threading.Thread(
            target=_loop, name="pdf-cleanup-worker", daemon=True
        )
        self._cleanup_thread.start()

    def stop_background_cleanup(self) -> None:
        self._stop_event.set()

    def allocate_upload_path(self) -> tuple[str, Path]:
        self.ensure_directories()
        file_id = uuid.uuid4().hex
        return file_id, config.UPLOAD_DIR / f"{file_id}.pdf"

    def register_file(
        self,
        file_id: str,
        original_filename: str,
        stored_path: Path,
        size_bytes: int,
        page_count: int,
        image_count: int,
        has_text: bool,
    ) -> UploadedFileRecord:
        record = UploadedFileRecord(
            file_id=file_id,
            original_filename=Path(original_filename).name,
            compressed_filename=build_compressed_filename(original_filename),
            stored_path=stored_path,
            size_bytes=size_bytes,
            page_count=page_count,
            image_count=image_count,
            has_text=has_text,
        )
        with self._lock:
            self._files[file_id] = record
        return record

    def get_file(self, file_id: str) -> Optional[UploadedFileRecord]:
        with self._lock:
            return self._files.get(file_id)

    def create_job(self, file_id: str, target_bytes: int) -> CompressionJob:
        self.ensure_directories()
        job_id = uuid.uuid4().hex
        temp_dir = config.TEMP_DIR / job_id
        temp_dir.mkdir(parents=True, exist_ok=True)
        output_path = config.OUTPUT_DIR / f"{job_id}.pdf"

        job = CompressionJob(
            job_id=job_id,
            file_id=file_id,
            target_bytes=target_bytes,
            output_path=output_path,
            temp_dir=temp_dir,
        )
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get_job(self, job_id: str) -> Optional[CompressionJob]:
        with self._lock:
            return self._jobs.get(job_id)

    def update_job(self, job_id: str, **kwargs: Any) -> Optional[CompressionJob]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            for key, value in kwargs.items():
                if hasattr(job, key):
                    setattr(job, key, value)
            job.updated_at = time.time()
            return job

    def cleanup_job_temp(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job and job.temp_dir:
            self._safe_remove_dir(job.temp_dir)

    def cleanup_session(
        self, file_id: Optional[str] = None, job_id: Optional[str] = None
    ) -> Dict[str, int]:
        removed_files = 0
        removed_jobs = 0

        jobs_to_remove = set()
        if job_id:
            jobs_to_remove.add(job_id)

        with self._lock:
            if file_id:
                for jid, job in list(self._jobs.items()):
                    if job.file_id == file_id:
                        jobs_to_remove.add(jid)

            for jid in jobs_to_remove:
                job = self._jobs.pop(jid, None)
                if job:
                    removed_jobs += 1
                    if job.output_path:
                        self._safe_remove_file(job.output_path)
                    if job.temp_dir:
                        self._safe_remove_dir(job.temp_dir)

            if file_id:
                record = self._files.pop(file_id, None)
                if record:
                    removed_files += 1
                    self._safe_remove_file(record.stored_path)

        return {"removed_files": removed_files, "removed_jobs": removed_jobs}

    def cleanup_expired(self, max_age_seconds: Optional[int] = None) -> int:
        cutoff = time.time() - (max_age_seconds or config.FILE_RETENTION_SECONDS)
        removed = 0

        with self._lock:
            expired_jobs = [
                jid
                for jid, job in self._jobs.items()
                if job.updated_at < cutoff
                and job.status in ("completed", "failed", "queued")
            ]
            for jid in expired_jobs:
                job = self._jobs.pop(jid, None)
                if job:
                    removed += 1
                    if job.output_path:
                        self._safe_remove_file(job.output_path)
                    if job.temp_dir:
                        self._safe_remove_dir(job.temp_dir)

            active_file_ids = {job.file_id for job in self._jobs.values()}
            expired_files = [
                fid
                for fid, rec in self._files.items()
                if rec.created_at < cutoff and fid not in active_file_ids
            ]
            for fid in expired_files:
                rec = self._files.pop(fid, None)
                if rec:
                    removed += 1
                    self._safe_remove_file(rec.stored_path)

        # Also clean orphaned files on disk older than cutoff
        for directory in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.TEMP_DIR):
            if not directory.exists():
                continue
            for entry in directory.iterdir():
                try:
                    if entry.stat().st_mtime < cutoff:
                        if entry.is_dir():
                            self._safe_remove_dir(entry)
                        else:
                            self._safe_remove_file(entry)
                        removed += 1
                except OSError:
                    continue

        return removed

    @staticmethod
    def _safe_remove_file(path: Path) -> None:
        try:
            if path.exists() and path.is_file():
                path.unlink()
        except OSError as exc:
            logger.debug("Could not delete file %s: %s", path, exc)

    @staticmethod
    def _safe_remove_dir(path: Path) -> None:
        try:
            if path.exists() and path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        except OSError as exc:
            logger.debug("Could not delete directory %s: %s", path, exc)
