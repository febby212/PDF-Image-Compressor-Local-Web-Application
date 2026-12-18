import logging
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import config
from services.image_compression import FORMAT_EXTENSIONS, ImageInfo

logger = logging.getLogger(__name__)


def build_compressed_image_filename(original_filename: str, output_format: str) -> str:
    """
    Sanitize original filename and append _compressed with the proper extension.
    Example: photo.jpg -> photo_compressed.jpg (or photo_compressed.webp).
    """
    name = Path(original_filename or "image.jpg").name
    stem = Path(name).stem
    orig_ext = Path(name).suffix.lower()

    safe_stem = re.sub(r"[^\w\-. ]+", "_", stem).strip(" ._")
    if not safe_stem:
        safe_stem = "image"

    fmt_upper = (output_format or "JPEG").upper()
    if fmt_upper == "JPEG" and orig_ext in (".jpg", ".jpeg"):
        ext = orig_ext
    else:
        ext = FORMAT_EXTENSIONS.get(fmt_upper, ".jpg")

    if safe_stem.lower().endswith("_compressed"):
        return f"{safe_stem}{ext}"
    return f"{safe_stem}_compressed{ext}"


@dataclass
class UploadedImageRecord:
    file_id: str
    original_filename: str
    stored_path: Path
    info: ImageInfo
    created_at: float = field(default_factory=time.time)


@dataclass
class ImageJobItem:
    file_id: str
    original_filename: str
    status: str = "queued"  # queued | processing | completed | failed
    output_path: Optional[Path] = None
    compressed_filename: Optional[str] = None
    output_format: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


@dataclass
class ImageCompressionJob:
    job_id: str
    file_ids: List[str]
    options: Dict[str, Any]
    output_dir: Path
    status: str = "queued"  # queued | processing | completed | failed
    progress: int = 0
    message: str = "Queued for compression..."
    current_file: str = ""
    processed_count: int = 0
    total_count: int = 0
    items: Dict[str, ImageJobItem] = field(default_factory=dict)
    summary: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class ImageFileManager:
    """Thread-safe manager for uploaded images, batch compression jobs, and cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._files: Dict[str, UploadedImageRecord] = {}
        self._jobs: Dict[str, ImageCompressionJob] = {}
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
                    logger.warning("Periodic image cleanup error: %s", exc)

        self._cleanup_thread = threading.Thread(
            target=_loop, name="img-cleanup-worker", daemon=True
        )
        self._cleanup_thread.start()

    def allocate_upload_path(self, suffix: str = ".img") -> tuple[str, Path]:
        self.ensure_directories()
        file_id = uuid.uuid4().hex
        safe_suffix = re.sub(r"[^a-zA-Z0-9.]", "", suffix or ".img")
        if not safe_suffix.startswith("."):
            safe_suffix = f".{safe_suffix}"
        return file_id, config.UPLOAD_DIR / f"img_{file_id}{safe_suffix}"

    def register_file(
        self,
        file_id: str,
        original_filename: str,
        stored_path: Path,
        info: ImageInfo,
    ) -> UploadedImageRecord:
        record = UploadedImageRecord(
            file_id=file_id,
            original_filename=Path(original_filename).name,
            stored_path=stored_path,
            info=info,
        )
        with self._lock:
            self._files[file_id] = record
        return record

    def get_file(self, file_id: str) -> Optional[UploadedImageRecord]:
        with self._lock:
            return self._files.get(file_id)

    def remove_file(self, file_id: str) -> bool:
        with self._lock:
            record = self._files.pop(file_id, None)
        if not record:
            return False
        self._safe_remove_file(record.stored_path)
        return True

    def create_job(
        self,
        file_records: List[UploadedImageRecord],
        options: Dict[str, Any],
    ) -> ImageCompressionJob:
        self.ensure_directories()
        job_id = uuid.uuid4().hex
        output_dir = config.OUTPUT_DIR / f"img_{job_id}"
        output_dir.mkdir(parents=True, exist_ok=True)

        items: Dict[str, ImageJobItem] = {}
        file_ids: List[str] = []
        for rec in file_records:
            file_ids.append(rec.file_id)
            items[rec.file_id] = ImageJobItem(
                file_id=rec.file_id,
                original_filename=rec.original_filename,
            )

        job = ImageCompressionJob(
            job_id=job_id,
            file_ids=file_ids,
            options=options,
            output_dir=output_dir,
            total_count=len(file_records),
            items=items,
        )
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get_job(self, job_id: str) -> Optional[ImageCompressionJob]:
        with self._lock:
            return self._jobs.get(job_id)

    def update_job(self, job_id: str, **kwargs: Any) -> Optional[ImageCompressionJob]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            for key, value in kwargs.items():
                if hasattr(job, key):
                    setattr(job, key, value)
            job.updated_at = time.time()
            return job

    def update_job_item(
        self, job_id: str, file_id: str, **kwargs: Any
    ) -> Optional[ImageJobItem]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or file_id not in job.items:
                return None
            item = job.items[file_id]
            for key, value in kwargs.items():
                if hasattr(item, key):
                    setattr(item, key, value)
            job.updated_at = time.time()
            return item

    def get_job_snapshot(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Return a thread-safe serialized snapshot of the job without internal paths."""
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None

            items_list = []
            for fid in job.file_ids:
                item = job.items[fid]
                items_list.append(
                    {
                        "file_id": item.file_id,
                        "original_filename": item.original_filename,
                        "status": item.status,
                        "compressed_filename": item.compressed_filename,
                        "result": item.result,
                        "error": item.error,
                    }
                )

            return {
                "job_id": job.job_id,
                "status": job.status,
                "progress": job.progress,
                "message": job.message,
                "current_file": job.current_file,
                "processed_count": job.processed_count,
                "total_count": job.total_count,
                "items": items_list,
                "summary": job.summary,
                "error": job.error,
                "download_all_url": f"/api/image/download-all/{job.job_id}",
            }

    def cleanup_session(
        self,
        file_ids: Optional[List[str]] = None,
        job_id: Optional[str] = None,
    ) -> Dict[str, int]:
        removed_files = 0
        removed_jobs = 0

        with self._lock:
            if job_id:
                job = self._jobs.pop(job_id, None)
                if job:
                    removed_jobs += 1
                    self._safe_remove_dir(job.output_dir)

            if file_ids:
                for fid in file_ids:
                    rec = self._files.pop(fid, None)
                    if rec:
                        removed_files += 1
                        self._safe_remove_file(rec.stored_path)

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
                    self._safe_remove_dir(job.output_dir)

            active_file_ids = {
                fid for job in self._jobs.values() for fid in job.file_ids
            }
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

        return removed

    @staticmethod
    def _safe_remove_file(path: Path) -> None:
        try:
            if path.exists() and path.is_file():
                path.unlink()
        except OSError as exc:
            logger.debug("Could not delete image file %s: %s", path, exc)

    @staticmethod
    def _safe_remove_dir(path: Path) -> None:
        try:
            if path.exists() and path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        except OSError as exc:
            logger.debug("Could not delete image directory %s: %s", path, exc)
