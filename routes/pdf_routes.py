import logging
import math
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, render_template, request, send_file

import config
from services.compression_engine import (
    CompressionError,
    GhostscriptNotFoundError,
    compress_pdf_to_target,
    is_ghostscript_available,
)
from services.file_manager import FileManager
from services.pdf_analyzer import (
    CorruptedPDFError,
    EncryptedPDFError,
    InvalidPDFError,
    PDFInfo,
    PDFValidationError,
    analyze_pdf,
    format_file_size,
)

logger = logging.getLogger(__name__)

pdf_bp = Blueprint("pdf", __name__)
file_manager = FileManager()
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pdf-compress")


def _run_compression_job(job_id: str) -> None:
    """Background worker executing adaptive Ghostscript compression."""
    job = file_manager.get_job(job_id)
    if not job:
        return

    file_record = file_manager.get_file(job.file_id)
    if not file_record or not file_record.stored_path.exists():
        file_manager.update_job(
            job_id,
            status="failed",
            progress=0,
            message="Uploaded file is no longer available.",
            error="Uploaded file could not be found. Please upload your PDF again.",
        )
        return

    def _on_progress(
        status: str,
        progress: int,
        message: str,
        attempt: int,
        total: int,
        level_label: str,
    ) -> None:
        file_manager.update_job(
            job_id,
            status=status,
            progress=progress,
            message=message,
            current_attempt=attempt,
            total_attempts=total,
            current_level=level_label,
        )

    try:
        pdf_info = PDFInfo(
            size_bytes=file_record.size_bytes,
            page_count=file_record.page_count,
            image_count=file_record.image_count,
            has_text=file_record.has_text,
        )
        outcome = compress_pdf_to_target(
            input_path=file_record.stored_path,
            output_path=job.output_path,
            temp_dir=job.temp_dir,
            target_bytes=job.target_bytes,
            pdf_info=pdf_info,
            progress_cb=_on_progress,
        )

        result_payload = {
            "job_id": job_id,
            "original_filename": file_record.original_filename,
            "compressed_filename": file_record.compressed_filename,
            "page_count": outcome.page_count,
            "original_size_bytes": outcome.original_size,
            "original_size_formatted": format_file_size(outcome.original_size),
            "compressed_size_bytes": outcome.compressed_size,
            "compressed_size_formatted": format_file_size(outcome.compressed_size),
            "target_size_bytes": outcome.target_size,
            "target_size_formatted": format_file_size(outcome.target_size),
            "reduction_percent": outcome.reduction_percent,
            "target_achieved": outcome.target_achieved,
            "used_level": outcome.used_level,
            "attempts_made": outcome.attempts_made,
            "status_note": outcome.status_note,
            "download_url": f"/api/download/{job_id}",
        }

        file_manager.update_job(
            job_id,
            status="completed",
            progress=100,
            message="Compression complete!",
            result=result_payload,
            error=None,
        )
    except GhostscriptNotFoundError as exc:
        logger.error("Ghostscript missing for job %s: %s", job_id, exc)
        file_manager.update_job(
            job_id,
            status="failed",
            message="Ghostscript unavailable.",
            error=str(exc),
        )
    except CompressionError as exc:
        logger.warning("Compression failed for job %s: %s", job_id, exc)
        file_manager.update_job(
            job_id,
            status="failed",
            message="Compression failed.",
            error=str(exc),
        )
    except Exception:
        logger.exception("Unexpected error during compression job %s", job_id)
        file_manager.update_job(
            job_id,
            status="failed",
            message="Compression failed.",
            error="Compression failed. Please try another PDF.",
        )
    finally:
        file_manager.cleanup_job_temp(job_id)


@pdf_bp.route("/", methods=["GET"])
def index():
    return render_template(
        "index.html",
        max_upload_mb=config.MAX_UPLOAD_SIZE_MB,
        ghostscript_available=is_ghostscript_available(),
    )


@pdf_bp.route("/api/health", methods=["GET"])
def health():
    return jsonify(
        {
            "success": True,
            "status": "ok",
            "ghostscript_available": is_ghostscript_available(),
            "max_upload_size_mb": config.MAX_UPLOAD_SIZE_MB,
        }
    )


@pdf_bp.route("/api/upload", methods=["POST"])
def upload_pdf():
    if "file" not in request.files:
        return (
            jsonify({"success": False, "error": "Please upload a valid PDF file."}),
            400,
        )

    uploaded = request.files["file"]
    if not uploaded or not uploaded.filename:
        return (
            jsonify({"success": False, "error": "Please upload a valid PDF file."}),
            400,
        )

    if not uploaded.filename.lower().endswith(".pdf"):
        return (
            jsonify({"success": False, "error": "Please upload a valid PDF file."}),
            400,
        )

    file_id, stored_path = file_manager.allocate_upload_path()
    try:
        uploaded.save(str(stored_path))
        info = analyze_pdf(stored_path)
    except EncryptedPDFError as exc:
        stored_path.unlink(missing_ok=True)
        return jsonify({"success": False, "error": str(exc)}), 400
    except (InvalidPDFError, CorruptedPDFError, PDFValidationError) as exc:
        stored_path.unlink(missing_ok=True)
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception:
        logger.exception("Unexpected error saving/analyzing uploaded PDF")
        stored_path.unlink(missing_ok=True)
        return (
            jsonify(
                {"success": False, "error": "The uploaded PDF appears to be corrupted."}
            ),
            400,
        )

    record = file_manager.register_file(
        file_id=file_id,
        original_filename=uploaded.filename,
        stored_path=stored_path,
        size_bytes=info.size_bytes,
        page_count=info.page_count,
        image_count=info.image_count,
        has_text=info.has_text,
    )

    return jsonify(
        {
            "success": True,
            "file": {
                "file_id": record.file_id,
                "filename": record.original_filename,
                "compressed_filename": record.compressed_filename,
                "size_bytes": record.size_bytes,
                "size_formatted": format_file_size(record.size_bytes),
                "page_count": record.page_count,
                "image_count": record.image_count,
            },
        }
    )


@pdf_bp.route("/api/compress", methods=["POST"])
def start_compression():
    if not is_ghostscript_available():
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Ghostscript is not installed. Please install it first.",
                }
            ),
            503,
        )

    data = request.get_json(silent=True) or {}
    file_id = str(data.get("file_id", "")).strip()
    raw_target = data.get("target_size")
    unit = str(data.get("unit", "MB")).strip().upper()

    if not file_id:
        return (
            jsonify({"success": False, "error": "Please upload a PDF file first."}),
            400,
        )

    record = file_manager.get_file(file_id)
    if not record or not record.stored_path.exists():
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Uploaded file not found or expired. Please upload again.",
                }
            ),
            404,
        )

    if unit not in ("KB", "MB"):
        return (
            jsonify({"success": False, "error": "Invalid size unit. Use KB or MB."}),
            400,
        )

    try:
        target_value = float(raw_target)
    except (TypeError, ValueError):
        return (
            jsonify({"success": False, "error": "Please enter a valid target size."}),
            400,
        )

    if not math.isfinite(target_value) or target_value <= 0:
        return (
            jsonify(
                {"success": False, "error": "Target size must be greater than zero."}
            ),
            400,
        )

    multiplier = 1024 if unit == "KB" else 1024 * 1024
    target_bytes = int(round(target_value * multiplier))

    if target_bytes < config.MIN_TARGET_SIZE_BYTES:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Target size must be at least 10 KB.",
                }
            ),
            400,
        )

    job = file_manager.create_job(file_id=file_id, target_bytes=target_bytes)
    _executor.submit(_run_compression_job, job.job_id)

    return jsonify(
        {
            "success": True,
            "job_id": job.job_id,
            "status": job.status,
            "target_bytes": target_bytes,
            "target_formatted": format_file_size(target_bytes),
        }
    )


@pdf_bp.route("/api/progress/<job_id>", methods=["GET"])
def get_progress(job_id: str):
    job = file_manager.get_job(job_id)
    if not job:
        return (
            jsonify({"success": False, "error": "Compression job not found."}),
            404,
        )

    return jsonify(
        {
            "success": True,
            "job_id": job.job_id,
            "status": job.status,
            "progress": job.progress,
            "message": job.message,
            "current_attempt": job.current_attempt,
            "total_attempts": job.total_attempts,
            "current_level": job.current_level,
            "result": job.result,
            "error": job.error,
        }
    )


@pdf_bp.route("/api/download/<job_id>", methods=["GET"])
def download_compressed(job_id: str):
    job = file_manager.get_job(job_id)
    if not job or job.status != "completed" or not job.output_path:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Compressed PDF is not available for download.",
                }
            ),
            404,
        )

    if not job.output_path.exists():
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Compressed file has expired. Please compress again.",
                }
            ),
            404,
        )

    record = file_manager.get_file(job.file_id)
    download_name = (
        record.compressed_filename if record else "document_compressed.pdf"
    )

    return send_file(
        str(job.output_path),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=download_name,
    )


@pdf_bp.route("/api/reset", methods=["POST"])
def reset_session():
    data = request.get_json(silent=True) or {}
    file_id = data.get("file_id")
    job_id = data.get("job_id")

    stats = file_manager.cleanup_session(
        file_id=str(file_id).strip() if file_id else None,
        job_id=str(job_id).strip() if job_id else None,
    )
    return jsonify({"success": True, "cleaned": stats})
