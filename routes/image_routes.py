import io
import logging
import math
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from flask import Blueprint, jsonify, request, send_file
from PIL import Image, ImageOps

import config
from services.image_compression import (
    FORMAT_EXTENSIONS,
    FORMAT_MIMETYPES,
    MODE_LABELS,
    ImageCompressionError,
    ImageCompressionOptions,
    ImageValidationError,
    ResizeOptions,
    analyze_image,
    compress_image,
)
from services.image_manager import (
    ImageFileManager,
    UploadedImageRecord,
    build_compressed_image_filename,
)
from services.pdf_analyzer import format_file_size

logger = logging.getLogger(__name__)

image_bp = Blueprint("image", __name__)
image_manager = ImageFileManager()
_image_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="img-compress")


def _serialize_uploaded_image(record: UploadedImageRecord) -> Dict[str, Any]:
    info = record.info
    return {
        "file_id": record.file_id,
        "filename": record.original_filename,
        "size_bytes": info.size_bytes,
        "size_formatted": format_file_size(info.size_bytes),
        "width": info.width,
        "height": info.height,
        "resolution": f"{info.width} \u00d7 {info.height}",
        "format": info.format,
        "color_mode": info.color_mode,
        "has_transparency": info.has_transparency,
        "has_icc_profile": info.has_icc_profile,
        "has_gps": info.has_gps,
        "preview_url": f"/api/image/original/{record.file_id}",
    }


def _serve_web_preview(path: Path, fmt: str):
    """
    Serve an image for browser preview. Standard RGB/RGBA JPEG/PNG/WEBP are served
    directly for authentic pixel-accurate inspection. CMYK JPEGs or BMPs are rendered
    to sRGB PNG in memory if needed for cross-browser preview fidelity.
    """
    fmt_upper = (fmt or "").upper()
    try:
        with Image.open(path) as img:
            needs_web_render = fmt_upper == "BMP" or img.mode == "CMYK"
            raw_exif = img.getexif()
            orientation = raw_exif.get(0x0112, 1) if raw_exif else 1
            if orientation not in (1, None):
                needs_web_render = True

            if not needs_web_render:
                return send_file(
                    str(path),
                    mimetype=FORMAT_MIMETYPES.get(fmt_upper, "application/octet-stream"),
                    as_attachment=False,
                )

            transposed = ImageOps.exif_transpose(img)
            if transposed is None:
                transposed = img.copy()
            if transposed.mode == "CMYK":
                transposed = transposed.convert("RGB")
            buf = io.BytesIO()
            transposed.save(buf, format="PNG")
            buf.seek(0)
            return send_file(buf, mimetype="image/png", as_attachment=False)
    except Exception:
        return send_file(
            str(path),
            mimetype=FORMAT_MIMETYPES.get(fmt_upper, "application/octet-stream"),
            as_attachment=False,
        )


def _run_image_batch_job(job_id: str, options: ImageCompressionOptions) -> None:
    """Background worker processing uploaded images sequentially and independently."""
    job = image_manager.get_job(job_id)
    if not job:
        return

    total = len(job.file_ids)
    if total == 0:
        image_manager.update_job(
            job_id,
            status="failed",
            progress=0,
            message="No images to process.",
            error="No valid images were provided.",
        )
        return

    image_manager.update_job(
        job_id,
        status="processing",
        progress=2,
        message=f"Starting compression of {total} image{'s' if total != 1 else ''}...",
    )

    total_original_bytes = 0
    total_compressed_bytes = 0
    succeeded = 0
    failed = 0

    for idx, file_id in enumerate(job.file_ids):
        record = image_manager.get_file(file_id)
        if not record or not record.stored_path.exists():
            failed += 1
            image_manager.update_job_item(
                job_id,
                file_id,
                status="failed",
                error="Uploaded image is no longer available. Please upload again.",
            )
            image_manager.update_job(
                job_id,
                processed_count=idx + 1,
                progress=int(((idx + 1) / total) * 100),
            )
            continue

        base_progress = int((idx / total) * 100)
        image_manager.update_job(
            job_id,
            current_file=record.original_filename,
            progress=max(3, base_progress),
            message=f"Compressing {record.original_filename} ({idx + 1}/{total})...",
        )
        image_manager.update_job_item(job_id, file_id, status="processing")

        # Determine output extension & internal output path
        out_fmt = "WEBP" if options.output_format == "webp" else record.info.format
        if out_fmt == "JPEG" and record.info.has_transparency:
            out_fmt = "PNG"

        ext = FORMAT_EXTENSIONS.get(out_fmt, ".jpg")
        output_path = job.output_dir / f"{file_id}{ext}"
        compressed_name = build_compressed_image_filename(
            record.original_filename, out_fmt
        )

        try:
            outcome = compress_image(
                input_path=record.stored_path,
                output_path=output_path,
                options=options,
            )
            succeeded += 1
            total_original_bytes += outcome.original_size
            total_compressed_bytes += outcome.compressed_size

            # Recompute compressed filename if actual output format changed (e.g. transparency guard)
            compressed_name = build_compressed_image_filename(
                record.original_filename, outcome.output_format
            )

            item_result = {
                "file_id": file_id,
                "job_id": job_id,
                "original_filename": record.original_filename,
                "compressed_filename": compressed_name,
                "original_size_bytes": outcome.original_size,
                "original_size_formatted": format_file_size(outcome.original_size),
                "compressed_size_bytes": outcome.compressed_size,
                "compressed_size_formatted": format_file_size(outcome.compressed_size),
                "reduction_percent": outcome.reduction_percent,
                "original_width": outcome.original_width,
                "original_height": outcome.original_height,
                "original_resolution": f"{outcome.original_width} \u00d7 {outcome.original_height}",
                "compressed_width": outcome.compressed_width,
                "compressed_height": outcome.compressed_height,
                "compressed_resolution": f"{outcome.compressed_width} \u00d7 {outcome.compressed_height}",
                "original_format": outcome.original_format,
                "output_format": outcome.output_format,
                "mode": outcome.mode,
                "mode_label": outcome.mode_label,
                "used_quality": outcome.used_quality,
                "is_lossless": outcome.is_lossless,
                "kept_original": outcome.kept_original,
                "target_size_bytes": outcome.target_size,
                "target_size_formatted": (
                    format_file_size(outcome.target_size)
                    if outcome.target_size is not None
                    else None
                ),
                "target_achieved": outcome.target_achieved,
                "quality_indicator": outcome.quality_indicator,
                "psnr": outcome.psnr,
                "ssim": outcome.ssim,
                "status_note": outcome.status_note,
                "warning": outcome.warning,
                "original_preview_url": f"/api/image/original/{file_id}",
                "compressed_preview_url": f"/api/image/preview/{job_id}/{file_id}",
                "download_url": f"/api/image/download/{job_id}/{file_id}",
            }

            image_manager.update_job_item(
                job_id,
                file_id,
                status="completed",
                output_path=output_path,
                compressed_filename=compressed_name,
                output_format=outcome.output_format,
                result=item_result,
                error=None,
            )
        except (ImageValidationError, ImageCompressionError) as exc:
            failed += 1
            output_path.unlink(missing_ok=True)
            logger.warning(
                "Image compression failed for %s in job %s: %s",
                record.original_filename,
                job_id,
                exc,
            )
            image_manager.update_job_item(
                job_id,
                file_id,
                status="failed",
                error=str(exc),
            )
        except Exception:
            failed += 1
            output_path.unlink(missing_ok=True)
            logger.exception(
                "Unexpected error compressing %s in job %s",
                record.original_filename,
                job_id,
            )
            image_manager.update_job_item(
                job_id,
                file_id,
                status="failed",
                error="Compression failed for this image. Please try another file.",
            )

        image_manager.update_job(
            job_id,
            processed_count=idx + 1,
            progress=min(99, int(((idx + 1) / total) * 100)),
        )

    total_reduction = (
        round(
            ((total_original_bytes - total_compressed_bytes) / total_original_bytes)
            * 100.0,
            2,
        )
        if total_original_bytes > 0
        else 0.0
    )

    summary = {
        "total_files": total,
        "succeeded": succeeded,
        "failed": failed,
        "total_original_bytes": total_original_bytes,
        "total_original_formatted": format_file_size(total_original_bytes),
        "total_compressed_bytes": total_compressed_bytes,
        "total_compressed_formatted": format_file_size(total_compressed_bytes),
        "total_saved_bytes": max(0, total_original_bytes - total_compressed_bytes),
        "total_saved_formatted": format_file_size(
            max(0, total_original_bytes - total_compressed_bytes)
        ),
        "total_reduction_percent": total_reduction,
        "mode_label": MODE_LABELS.get(options.mode, "Balanced"),
    }

    if succeeded == 0:
        image_manager.update_job(
            job_id,
            status="failed",
            progress=100,
            current_file="",
            message="All images failed to compress.",
            summary=summary,
            error="None of the selected images could be compressed.",
        )
    else:
        msg = (
            f"Compressed {succeeded} of {total} image{'s' if total != 1 else ''} successfully!"
            if failed > 0
            else f"All {succeeded} image{'s' if succeeded != 1 else ''} compressed successfully!"
        )
        image_manager.update_job(
            job_id,
            status="completed",
            progress=100,
            current_file="",
            message=msg,
            summary=summary,
            error=None,
        )


@image_bp.route("/api/image/upload", methods=["POST"])
def upload_images():
    uploaded_list = request.files.getlist("files")
    if not uploaded_list and "file" in request.files:
        uploaded_list = request.files.getlist("file")

    uploaded_list = [f for f in uploaded_list if f and f.filename]
    if not uploaded_list:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Please select one or more image files (JPG, JPEG, PNG, WEBP, BMP).",
                }
            ),
            400,
        )

    if len(uploaded_list) > config.IMAGE_MAX_BATCH_FILES:
        return (
            jsonify(
                {
                    "success": False,
                    "error": f"You can upload up to {config.IMAGE_MAX_BATCH_FILES} images at once.",
                }
            ),
            400,
        )

    accepted: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    for uploaded in uploaded_list:
        orig_name = Path(uploaded.filename or "image").name
        suffix = Path(orig_name).suffix.lower() or ".img"
        file_id, stored_path = image_manager.allocate_upload_path(suffix=suffix)
        try:
            uploaded.save(str(stored_path))
            info = analyze_image(stored_path)
            record = image_manager.register_file(
                file_id=file_id,
                original_filename=orig_name,
                stored_path=stored_path,
                info=info,
            )
            accepted.append(_serialize_uploaded_image(record))
        except ImageValidationError as exc:
            stored_path.unlink(missing_ok=True)
            errors.append({"filename": orig_name, "error": str(exc)})
        except Exception:
            logger.exception("Unexpected error uploading image %s", orig_name)
            stored_path.unlink(missing_ok=True)
            errors.append(
                {
                    "filename": orig_name,
                    "error": "Could not read this image file. It may be corrupted.",
                }
            )

    if not accepted:
        first_err = errors[0]["error"] if errors else "No valid images were uploaded."
        return (
            jsonify({"success": False, "error": first_err, "errors": errors}),
            400,
        )

    return jsonify(
        {
            "success": True,
            "files": accepted,
            "errors": errors,
        }
    )


@image_bp.route("/api/image/file/<file_id>", methods=["DELETE"])
def remove_uploaded_image(file_id: str):
    removed = image_manager.remove_file(file_id.strip())
    return jsonify({"success": True, "removed": removed})


@image_bp.route("/api/image/compress", methods=["POST"])
def start_image_compression():
    data = request.get_json(silent=True) or {}

    raw_ids = data.get("file_ids")
    if raw_ids is None and data.get("file_id"):
        raw_ids = [data.get("file_id")]

    if not isinstance(raw_ids, list) or not raw_ids:
        return (
            jsonify({"success": False, "error": "Please upload at least one image first."}),
            400,
        )

    file_records: List[UploadedImageRecord] = []
    seen = set()
    for raw_id in raw_ids:
        fid = str(raw_id).strip()
        if not fid or fid in seen:
            continue
        seen.add(fid)
        rec = image_manager.get_file(fid)
        if rec and rec.stored_path.exists():
            file_records.append(rec)

    if not file_records:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Uploaded images were not found or have expired. Please upload again.",
                }
            ),
            404,
        )

    mode = str(data.get("mode", "balanced")).strip().lower()
    if mode not in MODE_LABELS:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Invalid compression mode. Choose maximum_quality, balanced, or smaller_file.",
                }
            ),
            400,
        )

    output_format = str(data.get("output_format", "original")).strip().lower()
    if output_format not in ("original", "webp"):
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Invalid output format. Choose original or webp.",
                }
            ),
            400,
        )

    webp_lossless = bool(data.get("webp_lossless", False))
    allow_png_quantization = bool(data.get("allow_png_quantization", False))
    strip_gps = bool(data.get("strip_gps", True))

    # Optional custom target size
    target_bytes: Optional[int] = None
    raw_target = data.get("target_size")
    if raw_target is not None and str(raw_target).strip() != "":
        unit = str(data.get("target_unit", data.get("unit", "MB"))).strip().upper()
        if unit not in ("KB", "MB"):
            return (
                jsonify({"success": False, "error": "Invalid target size unit. Use KB or MB."}),
                400,
            )
        try:
            target_val = float(raw_target)
        except (TypeError, ValueError):
            return (
                jsonify({"success": False, "error": "Please enter a valid target size."}),
                400,
            )
        if not math.isfinite(target_val) or target_val <= 0:
            return (
                jsonify({"success": False, "error": "Target size must be greater than zero."}),
                400,
            )
        mult = 1024 if unit == "KB" else 1024 * 1024
        target_bytes = int(round(target_val * mult))
        if target_bytes < config.IMAGE_MIN_TARGET_SIZE_BYTES:
            return (
                jsonify(
                    {
                        "success": False,
                        "error": "Minimum target size for images is 5 KB.",
                    }
                ),
                400,
            )

    # Optional manual resize
    resize_raw = data.get("resize") or {}
    resize_enabled = bool(resize_raw.get("enabled", False))
    resize_w: Optional[int] = None
    resize_h: Optional[int] = None
    maintain_aspect = bool(resize_raw.get("maintain_aspect", True))

    if resize_enabled:
        raw_w = resize_raw.get("width")
        raw_h = resize_raw.get("height")
        if raw_w is not None and str(raw_w).strip() != "":
            try:
                resize_w = int(raw_w)
                if resize_w <= 0 or resize_w > 30000:
                    raise ValueError()
            except (TypeError, ValueError):
                return (
                    jsonify({"success": False, "error": "Resize width must be between 1 and 30000 px."}),
                    400,
                )
        if raw_h is not None and str(raw_h).strip() != "":
            try:
                resize_h = int(raw_h)
                if resize_h <= 0 or resize_h > 30000:
                    raise ValueError()
            except (TypeError, ValueError):
                return (
                    jsonify({"success": False, "error": "Resize height must be between 1 and 30000 px."}),
                    400,
                )
        if resize_w is None and resize_h is None:
            resize_enabled = False

    options = ImageCompressionOptions(
        mode=mode,
        output_format=output_format,
        target_bytes=target_bytes,
        webp_lossless=webp_lossless,
        allow_png_quantization=allow_png_quantization,
        strip_gps=strip_gps,
        resize=ResizeOptions(
            enabled=resize_enabled,
            width=resize_w,
            height=resize_h,
            maintain_aspect=maintain_aspect,
        ),
    )

    job = image_manager.create_job(
        file_records=file_records,
        options={
            "mode": mode,
            "output_format": output_format,
            "target_bytes": target_bytes,
        },
    )
    _image_executor.submit(_run_image_batch_job, job.job_id, options)

    return jsonify(
        {
            "success": True,
            "job_id": job.job_id,
            "status": job.status,
            "total_files": job.total_count,
        }
    )


@image_bp.route("/api/image/progress/<job_id>", methods=["GET"])
def get_image_progress(job_id: str):
    snapshot = image_manager.get_job_snapshot(job_id)
    if not snapshot:
        return (
            jsonify({"success": False, "error": "Image compression job not found."}),
            404,
        )
    return jsonify({"success": True, **snapshot})


@image_bp.route("/api/image/original/<file_id>", methods=["GET"])
def get_original_image(file_id: str):
    record = image_manager.get_file(file_id)
    if not record or not record.stored_path.exists():
        return jsonify({"success": False, "error": "Original image not found."}), 404
    return _serve_web_preview(record.stored_path, record.info.format)


@image_bp.route("/api/image/preview/<job_id>/<file_id>", methods=["GET"])
def get_compressed_preview(job_id: str, file_id: str):
    job = image_manager.get_job(job_id)
    if not job or file_id not in job.items:
        return jsonify({"success": False, "error": "Compressed image not found."}), 404
    item = job.items[file_id]
    if item.status != "completed" or not item.output_path or not item.output_path.exists():
        return jsonify({"success": False, "error": "Compressed image not available."}), 404
    return _serve_web_preview(item.output_path, item.output_format or "JPEG")


@image_bp.route("/api/image/download/<job_id>", methods=["GET"])
@image_bp.route("/api/image/download/<job_id>/<file_id>", methods=["GET"])
def download_compressed_image(job_id: str, file_id: Optional[str] = None):
    job = image_manager.get_job(job_id)
    if not job:
        return (
            jsonify({"success": False, "error": "Compressed image not found."}),
            404,
        )

    target_file_id = file_id or request.args.get("file_id")
    if not target_file_id:
        # Default to first completed item if single-image job or unspecified
        for fid in job.file_ids:
            if job.items[fid].status == "completed":
                target_file_id = fid
                break

    if not target_file_id or target_file_id not in job.items:
        return (
            jsonify({"success": False, "error": "Compressed image not found."}),
            404,
        )

    item = job.items[target_file_id]
    if item.status != "completed" or not item.output_path or not item.output_path.exists():
        return (
            jsonify(
                {
                    "success": False,
                    "error": "Compressed image is not available for download.",
                }
            ),
            404,
        )

    mimetype = FORMAT_MIMETYPES.get(
        (item.output_format or "JPEG").upper(), "application/octet-stream"
    )
    return send_file(
        str(item.output_path),
        mimetype=mimetype,
        as_attachment=True,
        download_name=item.compressed_filename or "image_compressed.jpg",
    )


@image_bp.route("/api/image/download-all/<job_id>", methods=["GET"])
def download_all_images_zip(job_id: str):
    job = image_manager.get_job(job_id)
    if not job:
        return (
            jsonify({"success": False, "error": "Compression job not found."}),
            404,
        )

    completed_items = [
        job.items[fid]
        for fid in job.file_ids
        if job.items[fid].status == "completed"
        and job.items[fid].output_path
        and job.items[fid].output_path.exists()
    ]
    if not completed_items:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "No compressed images are available to download.",
                }
            ),
            404,
        )

    buf = io.BytesIO()
    used_names: Dict[str, int] = {}
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for item in completed_items:
            arcname = item.compressed_filename or "image_compressed.jpg"
            lower_name = arcname.lower()
            if lower_name in used_names:
                used_names[lower_name] += 1
                stem = Path(arcname).stem
                ext = Path(arcname).suffix
                arcname = f"{stem}_{used_names[lower_name]}{ext}"
            else:
                used_names[lower_name] = 1
            zf.write(str(item.output_path), arcname=arcname)

    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/zip",
        as_attachment=True,
        download_name="compressed_images.zip",
    )


@image_bp.route("/api/image/reset", methods=["POST"])
def reset_image_session():
    data = request.get_json(silent=True) or {}
    file_ids = data.get("file_ids")
    job_id = data.get("job_id")
    if file_ids is not None and not isinstance(file_ids, list):
        file_ids = [str(file_ids)]
    stats = image_manager.cleanup_session(
        file_ids=[str(f).strip() for f in file_ids if f] if file_ids else None,
        job_id=str(job_id).strip() if job_id else None,
    )
    return jsonify({"success": True, "cleaned": stats})
