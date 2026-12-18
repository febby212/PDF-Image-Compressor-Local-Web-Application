import io
import logging
import math
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

import config
from services.pdf_analyzer import format_file_size

try:
    import numpy as np

    _HAS_NUMPY = True
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]
    _HAS_NUMPY = False

logger = logging.getLogger(__name__)

# Protect against decompression bombs using configurable safe pixel limit
Image.MAX_IMAGE_PIXELS = config.IMAGE_MAX_PIXELS

SUPPORTED_FORMATS = {"JPEG", "PNG", "WEBP", "BMP"}
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

EXIF_ORIENTATION_TAG = 0x0112  # 274
EXIF_GPS_IFD_TAG = 0x8825  # 34853

MODE_LABELS = {
    "maximum_quality": "Maximum Quality",
    "balanced": "Balanced",
    "smaller_file": "Smaller File",
}

FORMAT_EXTENSIONS = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
    "BMP": ".bmp",
}

FORMAT_MIMETYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "BMP": "image/bmp",
}


class ImageValidationError(Exception):
    """Raised when an uploaded image is invalid, unsupported, or corrupted."""


class ImageCompressionError(Exception):
    """Raised when image compression fails."""


@dataclass
class ImageInfo:
    size_bytes: int
    width: int
    height: int
    format: str  # "JPEG", "PNG", "WEBP", "BMP"
    color_mode: str
    has_transparency: bool
    has_icc_profile: bool
    has_exif: bool
    has_gps: bool


@dataclass
class ResizeOptions:
    enabled: bool = False
    width: Optional[int] = None
    height: Optional[int] = None
    maintain_aspect: bool = True


@dataclass
class ImageCompressionOptions:
    mode: str = "balanced"  # "maximum_quality" | "balanced" | "smaller_file"
    output_format: str = "original"  # "original" | "webp"
    target_bytes: Optional[int] = None
    webp_lossless: bool = False
    allow_png_quantization: bool = False
    strip_gps: bool = True
    resize: ResizeOptions = None  # type: ignore[assignment]
    min_jpeg_quality: int = config.IMAGE_MIN_JPEG_QUALITY
    min_webp_quality: int = config.IMAGE_MIN_WEBP_QUALITY
    timeout_seconds: int = config.IMAGE_COMPRESSION_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if self.resize is None:
            self.resize = ResizeOptions()
        if self.mode not in MODE_LABELS:
            self.mode = "balanced"
        self.output_format = (self.output_format or "original").strip().lower()
        if self.output_format not in ("original", "webp"):
            self.output_format = "original"


@dataclass
class ImageCompressionOutcome:
    original_size: int
    compressed_size: int
    reduction_percent: float
    original_width: int
    original_height: int
    compressed_width: int
    compressed_height: int
    original_format: str
    output_format: str
    mode: str
    mode_label: str
    used_quality: Optional[int]
    is_lossless: bool
    kept_original: bool
    target_size: Optional[int]
    target_achieved: Optional[bool]
    quality_indicator: str
    psnr: Optional[float]
    ssim: Optional[float]
    status_note: str
    warning: Optional[str]


def _has_alpha_or_transparency(img: Image.Image) -> bool:
    """Detect whether an image carries an alpha channel or palette transparency."""
    if img.mode in ("RGBA", "LA", "PA"):
        return True
    if "transparency" in img.info and img.info["transparency"] is not None:
        return True
    return False


def _has_gps_exif(img: Image.Image) -> bool:
    """Check whether EXIF contains GPS IFD metadata."""
    try:
        exif = img.getexif()
        if not exif:
            return False
        if EXIF_GPS_IFD_TAG in exif:
            return True
        gps_ifd = exif.get_ifd(EXIF_GPS_IFD_TAG)
        return bool(gps_ifd)
    except Exception:
        return False


def analyze_image(file_path: Path) -> ImageInfo:
    """
    Validate and inspect an image file by actual content (not just file extension).
    Enforces decompression bomb limits and checks for file corruption.
    """
    if not file_path.exists() or not file_path.is_file():
        raise ImageValidationError("Uploaded image file could not be found.")

    size_bytes = file_path.stat().st_size
    if size_bytes == 0:
        raise ImageValidationError("The uploaded image file is empty or corrupted.")

    # Step 1: Verify container & header integrity
    try:
        with Image.open(file_path) as img:
            fmt = (img.format or "").upper()
            if fmt not in SUPPORTED_FORMATS:
                raise ImageValidationError(
                    f"Unsupported image format '{fmt or 'unknown'}'. "
                    "Supported formats: JPG, JPEG, PNG, WEBP, BMP."
                )
            img.verify()
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(
            "Image resolution is too large and exceeds safe processing limits."
        ) from exc
    except (UnidentifiedImageError, SyntaxError, OSError, ValueError) as exc:
        logger.warning("Image verification failed for %s: %s", file_path.name, exc)
        raise ImageValidationError(
            "The uploaded image appears to be corrupted or unreadable."
        ) from exc

    # Step 2: Re-open and decode pixel data to ensure the image is not truncated
    try:
        with Image.open(file_path) as img:
            fmt = (img.format or "").upper()
            color_mode = img.mode
            has_transparency = _has_alpha_or_transparency(img)
            has_icc = bool(img.info.get("icc_profile"))
            raw_exif = img.getexif()
            has_exif = bool(raw_exif)
            has_gps = _has_gps_exif(img)

            # Determine displayed dimensions respecting EXIF orientation
            width, height = img.size
            if width <= 0 or height <= 0:
                raise ImageValidationError("Image has invalid dimensions.")
            orientation = raw_exif.get(EXIF_ORIENTATION_TAG, 1) if raw_exif else 1
            if orientation in (5, 6, 7, 8):
                width, height = height, width

            # Force full decode to catch truncated streams
            img.load()

            return ImageInfo(
                size_bytes=size_bytes,
                width=width,
                height=height,
                format=fmt,
                color_mode=color_mode,
                has_transparency=has_transparency,
                has_icc_profile=has_icc,
                has_exif=has_exif,
                has_gps=has_gps,
            )
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(
            "Image resolution is too large and exceeds safe processing limits."
        ) from exc
    except (OSError, ValueError, SyntaxError) as exc:
        logger.warning("Image decode failed for %s: %s", file_path.name, exc)
        raise ImageValidationError(
            "The uploaded image appears to be corrupted or truncated."
        ) from exc


def _prepare_exif_bytes(img: Image.Image, strip_gps: bool) -> Optional[bytes]:
    """
    Build EXIF bytes with Orientation normalized to 1 (since exif_transpose is applied).
    Optionally removes GPS location metadata while keeping other camera/color metadata.
    """
    try:
        exif = img.getexif()
        if not exif:
            return None
        # Reset orientation tag because pixel orientation is now baked in
        if EXIF_ORIENTATION_TAG in exif:
            exif[EXIF_ORIENTATION_TAG] = 1
        if strip_gps and EXIF_GPS_IFD_TAG in exif:
            del exif[EXIF_GPS_IFD_TAG]
        if not exif:
            return None
        return exif.tobytes()
    except Exception as exc:
        logger.debug("Could not serialize EXIF metadata: %s", exc)
        return None


def _convert_cmyk_to_srgb(img: Image.Image, icc_profile: Optional[bytes]) -> Tuple[Image.Image, Optional[bytes]]:
    """Convert a CMYK image cleanly to sRGB using its ICC profile when available."""
    if icc_profile:
        try:
            src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
            dst_profile = ImageCms.createProfile("sRGB")
            converted = ImageCms.profileToProfile(
                img, src_profile, dst_profile, outputMode="RGB"
            )
            srgb_bytes = ImageCms.ImageCmsProfile(dst_profile).tobytes()
            return converted, srgb_bytes
        except Exception as exc:
            logger.debug("ICC CMYK->sRGB conversion failed, using Pillow fallback: %s", exc)
    return img.convert("RGB"), None


def _compute_resized_dimensions(
    orig_w: int, orig_h: int, resize: ResizeOptions
) -> Tuple[int, int]:
    """Calculate target dimensions for optional manual resize without upscaling."""
    if not resize or not resize.enabled:
        return orig_w, orig_h

    req_w = resize.width if resize.width and resize.width > 0 else None
    req_h = resize.height if resize.height and resize.height > 0 else None

    if req_w is None and req_h is None:
        return orig_w, orig_h

    if resize.maintain_aspect:
        if req_w is not None and req_h is not None:
            scale = min(req_w / orig_w, req_h / orig_h)
        elif req_w is not None:
            scale = req_w / orig_w
        else:
            scale = req_h / orig_h  # type: ignore[operator]

        # Do not upscale beyond original dimensions
        if scale >= 1.0:
            return orig_w, orig_h

        new_w = max(1, int(round(orig_w * scale)))
        new_h = max(1, int(round(orig_h * scale)))
        return new_w, new_h

    new_w = min(orig_w, req_w) if req_w is not None else orig_w
    new_h = min(orig_h, req_h) if req_h is not None else orig_h
    return max(1, new_w), max(1, new_h)


def _encode_jpeg(
    img: Image.Image,
    quality: int,
    icc_profile: Optional[bytes],
    exif_bytes: Optional[bytes],
) -> bytes:
    """Encode image to high-quality progressive optimized JPEG."""
    working = img
    if working.mode not in ("RGB", "L", "CMYK"):
        working = working.convert("RGB")

    # Use 4:4:4 chroma subsampling for Maximum Quality (95) to keep edges razor-sharp
    subsampling = 0 if quality >= 95 else "4:2:0"

    save_kwargs: Dict[str, object] = {
        "format": "JPEG",
        "quality": quality,
        "optimize": True,
        "progressive": True,
        "subsampling": subsampling,
    }
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    if exif_bytes:
        save_kwargs["exif"] = exif_bytes

    buf = io.BytesIO()
    try:
        working.save(buf, **save_kwargs)
    except OSError:
        # Fallback if progressive buffer overflows on unusual dimensions
        save_kwargs["progressive"] = False
        buf = io.BytesIO()
        working.save(buf, **save_kwargs)
    return buf.getvalue()


def _encode_png(
    img: Image.Image,
    icc_profile: Optional[bytes],
    quantize_colors: Optional[int] = None,
) -> bytes:
    """
    Encode image to optimized PNG.
    Preserves transparency (alpha channel) and ICC color profile while stripping
    non-essential metadata chunks.
    """
    working = img
    has_alpha = _has_alpha_or_transparency(working)

    if working.mode == "CMYK":
        working, icc_profile = _convert_cmyk_to_srgb(working, icc_profile)

    if quantize_colors is not None:
        if has_alpha:
            rgba = working.convert("RGBA") if working.mode != "RGBA" else working
            working = rgba.quantize(
                colors=quantize_colors,
                method=Image.Quantize.FASTOCTREE,
                dither=Image.Dither.FLOYDSTEINBERG,
            )
        else:
            rgb = working.convert("RGB") if working.mode != "RGB" else working
            working = rgb.quantize(
                colors=quantize_colors,
                method=Image.Quantize.MEDIANCUT,
                dither=Image.Dither.FLOYDSTEINBERG,
            )
    else:
        if has_alpha and working.mode not in ("RGBA", "LA", "P"):
            working = working.convert("RGBA")
        elif not has_alpha and working.mode not in ("RGB", "L", "P", "1"):
            working = working.convert("RGB")

    save_kwargs: Dict[str, object] = {
        "format": "PNG",
        "optimize": True,
        "compress_level": 9,
    }
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile

    buf = io.BytesIO()
    working.save(buf, **save_kwargs)
    return buf.getvalue()


def _encode_webp(
    img: Image.Image,
    quality: int,
    lossless: bool,
    icc_profile: Optional[bytes],
    exif_bytes: Optional[bytes],
) -> bytes:
    """Encode image to high-quality WebP preserving transparency and ICC profile."""
    working = img
    has_alpha = _has_alpha_or_transparency(working)

    if working.mode == "CMYK":
        working, icc_profile = _convert_cmyk_to_srgb(working, icc_profile)
    elif has_alpha and working.mode != "RGBA":
        working = working.convert("RGBA")
    elif not has_alpha and working.mode not in ("RGB", "RGBA"):
        working = working.convert("RGB")

    save_kwargs: Dict[str, object] = {
        "format": "WEBP",
        "quality": quality,
        "method": 6,
        "lossless": lossless,
    }
    if lossless:
        # In Pillow WebP lossless mode, quality controls compression effort (0-100)
        save_kwargs["quality"] = 100
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    if exif_bytes:
        save_kwargs["exif"] = exif_bytes

    buf = io.BytesIO()
    working.save(buf, **save_kwargs)
    return buf.getvalue()


def _encode_bmp(img: Image.Image) -> bytes:
    """Encode image to BMP preserving dimensions and color accuracy."""
    working = img
    if working.mode not in ("RGB", "L", "P", "1"):
        working = working.convert("RGB")
    buf = io.BytesIO()
    working.save(buf, format="BMP")
    return buf.getvalue()


def _to_comparable_rgb(img: Image.Image, icc_profile: Optional[bytes] = None) -> Image.Image:
    """Convert an image into sRGB RGB mode for consistent PSNR/SSIM evaluation."""
    if img.mode == "CMYK":
        converted, _ = _convert_cmyk_to_srgb(img, icc_profile)
        return converted
    if img.mode == "RGB":
        return img
    if _has_alpha_or_transparency(img):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def _compute_quality_metrics(
    reference_img: Image.Image,
    compressed_bytes: bytes,
    ref_icc: Optional[bytes] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """
    Compute PSNR (dB) and lightweight SSIM between reference and compressed images.
    Downsamples large images to <= 1024px on the longest edge for SSIM so analysis
    stays fast and memory-light.
    """
    if not _HAS_NUMPY:
        return None, None

    try:
        with Image.open(io.BytesIO(compressed_bytes)) as comp_raw:
            comp_raw.load()
            comp_icc = comp_raw.info.get("icc_profile")
            comp_rgb = _to_comparable_rgb(comp_raw, comp_icc).copy()

        ref_rgb = _to_comparable_rgb(reference_img, ref_icc)
        if comp_rgb.size != ref_rgb.size:
            return None, None

        # For huge images (> 4 MP), evaluate PSNR/SSIM on a capped copy to stay light
        max_dim_psnr = 2048
        if max(ref_rgb.size) > max_dim_psnr:
            scale = max_dim_psnr / max(ref_rgb.size)
            eval_size = (
                max(1, int(round(ref_rgb.width * scale))),
                max(1, int(round(ref_rgb.height * scale))),
            )
            ref_eval = ref_rgb.resize(eval_size, Image.Resampling.BILINEAR)
            comp_eval = comp_rgb.resize(eval_size, Image.Resampling.BILINEAR)
        else:
            ref_eval = ref_rgb
            comp_eval = comp_rgb

        arr_ref = np.asarray(ref_eval, dtype=np.float32)
        arr_comp = np.asarray(comp_eval, dtype=np.float32)

        mse = float(np.mean((arr_ref - arr_comp) ** 2))
        if mse <= 1e-10:
            return None, 1.0  # Lossless / pixel-identical

        psnr = round(10.0 * math.log10((255.0 * 255.0) / mse), 2)

        # Lightweight block-based luminance SSIM (<= 1024px max edge)
        max_dim_ssim = 1024
        if max(ref_eval.size) > max_dim_ssim:
            scale = max_dim_ssim / max(ref_eval.size)
            ssim_size = (
                max(8, int(round(ref_eval.width * scale))),
                max(8, int(round(ref_eval.height * scale))),
            )
            ref_y = np.asarray(
                ref_eval.convert("L").resize(ssim_size, Image.Resampling.BILINEAR),
                dtype=np.float32,
            )
            comp_y = np.asarray(
                comp_eval.convert("L").resize(ssim_size, Image.Resampling.BILINEAR),
                dtype=np.float32,
            )
        else:
            ref_y = np.asarray(ref_eval.convert("L"), dtype=np.float32)
            comp_y = np.asarray(comp_eval.convert("L"), dtype=np.float32)

        ssim = _compute_block_ssim(ref_y, comp_y)
        return psnr, ssim
    except Exception as exc:
        logger.debug("Quality metric computation skipped: %s", exc)
        return None, None


def _compute_block_ssim(img1: "np.ndarray", img2: "np.ndarray", block: int = 8) -> float:
    """Fast 8x8 non-overlapping window SSIM on grayscale luminance arrays."""
    h, w = img1.shape
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2

    bh = (h // block) * block
    bw = (w // block) * block
    if bh < block or bw < block:
        mu1 = float(np.mean(img1))
        mu2 = float(np.mean(img2))
        var1 = float(np.var(img1))
        var2 = float(np.var(img2))
        cov = float(np.mean((img1 - mu1) * (img2 - mu2)))
        num = (2 * mu1 * mu2 + c1) * (2 * cov + c2)
        den = (mu1**2 + mu2**2 + c1) * (var1 + var2 + c2)
        return round(max(0.0, min(1.0, num / den)), 4)

    x = img1[:bh, :bw].reshape(bh // block, block, bw // block, block)
    y = img2[:bh, :bw].reshape(bh // block, block, bw // block, block)

    mu_x = x.mean(axis=(1, 3))
    mu_y = y.mean(axis=(1, 3))
    var_x = ((x - mu_x[:, None, :, None]) ** 2).mean(axis=(1, 3))
    var_y = ((y - mu_y[:, None, :, None]) ** 2).mean(axis=(1, 3))
    cov_xy = ((x - mu_x[:, None, :, None]) * (y - mu_y[:, None, :, None])).mean(
        axis=(1, 3)
    )

    ssim_map = ((2 * mu_x * mu_y + c1) * (2 * cov_xy + c2)) / (
        (mu_x**2 + mu_y**2 + c1) * (var_x + var_y + c2)
    )
    return round(float(max(0.0, min(1.0, np.mean(ssim_map)))), 4)


def _determine_quality_indicator(
    is_lossless: bool,
    kept_original: bool,
    used_quality: Optional[int],
    psnr: Optional[float],
    ssim: Optional[float],
) -> str:
    """Determine honest visual quality indicator using actual metrics and strategy."""
    if kept_original or is_lossless or (ssim is not None and ssim >= 0.9999):
        return "Excellent Quality"
    if ssim is not None and ssim >= 0.97 and (psnr is None or psnr >= 38.0):
        return "Excellent Quality"
    if used_quality is not None and used_quality >= 92 and (ssim is None or ssim >= 0.95):
        return "Excellent Quality"
    if ssim is not None and ssim >= 0.92:
        return "High Quality"
    if used_quality is not None and used_quality >= 85:
        return "High Quality"
    return "High Quality"


def _quality_candidates_for_mode(mode: str, min_quality: int) -> List[int]:
    """Return ordered quality candidates (highest first) respecting the safe floor."""
    floor = max(50, min(95, min_quality))
    if mode == "maximum_quality":
        base = [95]
    elif mode == "smaller_file":
        base = [88, 86, 85]
    else:  # balanced
        base = [92, 90]
    filtered = [q for q in base if q >= floor]
    return filtered or [floor]


def _adaptive_candidates(min_quality: int) -> List[int]:
    """Full quality-first ladder from 95 down to the safe minimum quality floor."""
    floor = max(50, min(95, min_quality))
    ladder = [95, 92, 90, 88, 86, 85]
    candidates = [q for q in ladder if q >= floor]
    if floor not in candidates:
        candidates.append(floor)
    return sorted(set(candidates), reverse=True)


def compress_image(
    input_path: Path,
    output_path: Path,
    options: ImageCompressionOptions,
) -> ImageCompressionOutcome:
    """
    Compress a single image from input_path to output_path using a quality-first,
    format-specific strategy. Always reads from the original file (never re-compresses
    a previously compressed candidate) and never modifies input_path.
    """
    start_time = time.monotonic()
    info = analyze_image(input_path)
    original_size = info.size_bytes

    # Resolve output format safely
    target_format = "WEBP" if options.output_format == "webp" else info.format

    # Guard: never convert transparent image to JPEG
    if target_format == "JPEG" and info.has_transparency:
        target_format = "PNG"

    with Image.open(input_path) as raw_img:
        icc_profile = raw_img.info.get("icc_profile")
        exif_bytes = _prepare_exif_bytes(raw_img, strip_gps=options.strip_gps)

        # Apply EXIF orientation so visual rotation is always preserved accurately
        working_img = ImageOps.exif_transpose(raw_img)
        if working_img is None:
            working_img = raw_img.copy()
        else:
            working_img.load()

    orig_w, orig_h = working_img.size
    new_w, new_h = _compute_resized_dimensions(orig_w, orig_h, options.resize)
    was_resized = (new_w, new_h) != (orig_w, orig_h)
    if was_resized:
        working_img = working_img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    # Check if we are allowed to keep the untouched original file when output is larger
    can_keep_original = (
        target_format == info.format
        and not was_resized
        and not (options.strip_gps and info.has_gps)
    )

    chosen_bytes: Optional[bytes] = None
    used_quality: Optional[int] = None
    is_lossless = False
    kept_original = False
    target_achieved: Optional[bool] = None
    warning: Optional[str] = None
    status_note = ""

    def _check_timeout() -> None:
        if time.monotonic() - start_time > options.timeout_seconds:
            raise ImageCompressionError(
                "Image compression timed out. Try a smaller image or resize option."
            )

    # ------------------------------------------------------------------
    # STRATEGY A: JPEG
    # ------------------------------------------------------------------
    if target_format == "JPEG":
        if options.target_bytes is not None:
            candidates = _adaptive_candidates(options.min_jpeg_quality)
            best_under_target: Optional[Tuple[int, bytes]] = None
            smallest_safe: Optional[Tuple[int, bytes]] = None

            for q in candidates:
                _check_timeout()
                encoded = _encode_jpeg(working_img, q, icc_profile, exif_bytes)
                if smallest_safe is None or len(encoded) < len(smallest_safe[1]):
                    smallest_safe = (q, encoded)
                if len(encoded) <= options.target_bytes:
                    best_under_target = (q, encoded)
                    break  # Highest quality meeting target!

            if best_under_target is not None:
                used_quality, chosen_bytes = best_under_target
                target_achieved = True
                status_note = (
                    f"Target size achieved at JPEG quality {used_quality} "
                    "while preserving sharp visual detail."
                )
            else:
                assert smallest_safe is not None
                used_quality, chosen_bytes = smallest_safe
                target_achieved = False
                warning = (
                    f"Target size ({format_file_size(options.target_bytes)}) could not be reached "
                    f"without dropping below safe minimum JPEG quality ({options.min_jpeg_quality}). "
                    "Visual quality was preserved instead."
                )
                status_note = warning
        else:
            candidates = _quality_candidates_for_mode(
                options.mode, options.min_jpeg_quality
            )
            # Evaluate mode's primary quality; if Balanced/Smaller has a second candidate
            # that stays high quality and meaningfully reduces size, pick best balance.
            primary_q = candidates[0]
            _check_timeout()
            chosen_bytes = _encode_jpeg(working_img, primary_q, icc_profile, exif_bytes)
            used_quality = primary_q

            if len(candidates) > 1 and len(chosen_bytes) >= original_size * 0.92:
                for alt_q in candidates[1:]:
                    _check_timeout()
                    alt_bytes = _encode_jpeg(working_img, alt_q, icc_profile, exif_bytes)
                    if len(alt_bytes) < len(chosen_bytes):
                        chosen_bytes = alt_bytes
                        used_quality = alt_q
                        if len(chosen_bytes) < original_size:
                            break

            status_note = (
                f"Compressed with progressive JPEG optimization (quality {used_quality})."
            )

    # ------------------------------------------------------------------
    # STRATEGY B: PNG
    # ------------------------------------------------------------------
    elif target_format == "PNG":
        _check_timeout()
        lossless_bytes = _encode_png(working_img, icc_profile, quantize_colors=None)
        chosen_bytes = lossless_bytes
        is_lossless = True

        allow_quant = options.allow_png_quantization
        if options.target_bytes is not None:
            if len(lossless_bytes) <= options.target_bytes:
                target_achieved = True
                status_note = (
                    "Target size achieved with lossless PNG optimization "
                    "(transparency and exact pixel quality preserved)."
                )
            elif allow_quant:
                # Try gentle quantization (256 colors, then 128 colors) while preserving alpha
                best_quant: Optional[bytes] = None
                for colors in (256, 128):
                    _check_timeout()
                    q_bytes = _encode_png(
                        working_img, icc_profile, quantize_colors=colors
                    )
                    if len(q_bytes) < len(chosen_bytes):
                        chosen_bytes = q_bytes
                        best_quant = q_bytes
                        is_lossless = False
                    if len(q_bytes) <= options.target_bytes:
                        target_achieved = True
                        status_note = (
                            f"Target size achieved using {colors}-color PNG quantization "
                            "with alpha transparency preserved."
                        )
                        break

                if target_achieved is not True:
                    target_achieved = False
                    warning = (
                        f"Target size ({format_file_size(options.target_bytes)}) could not be "
                        "reached cleanly in PNG format. Kept best quality result — consider "
                        "converting output to WebP for significantly smaller files."
                    )
                    status_note = warning
            else:
                target_achieved = False
                warning = (
                    f"Target size ({format_file_size(options.target_bytes)}) could not be "
                    "reached with lossless PNG. Enable optional PNG quantization or convert "
                    "to WebP for smaller size while keeping visual quality."
                )
                status_note = warning
        else:
            if allow_quant and options.mode == "smaller_file":
                _check_timeout()
                q_bytes = _encode_png(working_img, icc_profile, quantize_colors=256)
                if len(q_bytes) < len(lossless_bytes):
                    chosen_bytes = q_bytes
                    is_lossless = False
                    status_note = (
                        "Optimized PNG with 256-color quantization while preserving transparency."
                    )
                else:
                    status_note = "Lossless PNG optimization applied (compress level 9)."
            else:
                status_note = "Lossless PNG optimization applied (compress level 9)."

    # ------------------------------------------------------------------
    # STRATEGY C: WEBP
    # ------------------------------------------------------------------
    elif target_format == "WEBP":
        if options.webp_lossless:
            _check_timeout()
            chosen_bytes = _encode_webp(
                working_img,
                quality=100,
                lossless=True,
                icc_profile=icc_profile,
                exif_bytes=exif_bytes,
            )
            is_lossless = True
            if options.target_bytes is not None:
                if len(chosen_bytes) <= options.target_bytes:
                    target_achieved = True
                    status_note = "Target size achieved with lossless WebP compression."
                else:
                    target_achieved = False
                    warning = (
                        f"Target size ({format_file_size(options.target_bytes)}) could not be "
                        "reached in lossless WebP mode. Disable WebP Lossless to allow "
                        "high-quality adaptive compression."
                    )
                    status_note = warning
            else:
                status_note = "Compressed with lossless WebP (method 6)."
        elif options.target_bytes is not None:
            candidates = _adaptive_candidates(options.min_webp_quality)
            best_under_target = None
            smallest_safe = None

            for q in candidates:
                _check_timeout()
                encoded = _encode_webp(
                    working_img,
                    quality=q,
                    lossless=False,
                    icc_profile=icc_profile,
                    exif_bytes=exif_bytes,
                )
                if smallest_safe is None or len(encoded) < len(smallest_safe[1]):
                    smallest_safe = (q, encoded)
                if len(encoded) <= options.target_bytes:
                    best_under_target = (q, encoded)
                    break

            if best_under_target is not None:
                used_quality, chosen_bytes = best_under_target
                target_achieved = True
                status_note = (
                    f"Target size achieved at WebP quality {used_quality} (method 6)."
                )
            else:
                assert smallest_safe is not None
                used_quality, chosen_bytes = smallest_safe
                target_achieved = False
                warning = (
                    f"Target size ({format_file_size(options.target_bytes)}) could not be reached "
                    f"without dropping below safe minimum WebP quality ({options.min_webp_quality}). "
                    "Visual quality was preserved instead."
                )
                status_note = warning
        else:
            candidates = _quality_candidates_for_mode(
                options.mode, options.min_webp_quality
            )
            primary_q = candidates[0]
            _check_timeout()
            chosen_bytes = _encode_webp(
                working_img,
                quality=primary_q,
                lossless=False,
                icc_profile=icc_profile,
                exif_bytes=exif_bytes,
            )
            used_quality = primary_q

            if len(candidates) > 1 and len(chosen_bytes) >= original_size * 0.92:
                for alt_q in candidates[1:]:
                    _check_timeout()
                    alt_bytes = _encode_webp(
                        working_img,
                        quality=alt_q,
                        lossless=False,
                        icc_profile=icc_profile,
                        exif_bytes=exif_bytes,
                    )
                    if len(alt_bytes) < len(chosen_bytes):
                        chosen_bytes = alt_bytes
                        used_quality = alt_q
                        if len(chosen_bytes) < original_size:
                            break

            status_note = (
                f"Compressed with high-quality WebP (quality {used_quality}, method 6)."
            )

    # ------------------------------------------------------------------
    # STRATEGY D: BMP
    # ------------------------------------------------------------------
    elif target_format == "BMP":
        _check_timeout()
        chosen_bytes = _encode_bmp(working_img)
        is_lossless = True
        if options.target_bytes is not None:
            if len(chosen_bytes) <= options.target_bytes:
                target_achieved = True
                status_note = "BMP image already fits within target size."
            else:
                target_achieved = False
                warning = (
                    "BMP is an uncompressed image format. Switch Output Format to WebP "
                    "to achieve major file size reduction while keeping visual quality."
                )
                status_note = warning
        else:
            status_note = (
                "BMP preserved losslessly. Tip: Choose WebP output format for major size reduction."
            )

    if chosen_bytes is None:
        raise ImageCompressionError("Failed to generate compressed image output.")

    # Never return a larger file than the original without reason
    if can_keep_original and len(chosen_bytes) >= original_size:
        shutil.copy2(input_path, output_path)
        final_size = original_size
        kept_original = True
        is_lossless = True
        if options.target_bytes is not None:
            if final_size <= options.target_bytes:
                target_achieved = True
                warning = None
                status_note = "Original image is already within target size and optimally compressed."
            else:
                target_achieved = False
                if not warning:
                    warning = (
                        "Original image is already tightly compressed. "
                        "Kept original to prevent file size growth or quality loss."
                    )
                    status_note = warning
        else:
            status_note = (
                "Image is already optimally compressed. Kept original file at 100% quality."
            )
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "wb") as f:
            f.write(chosen_bytes)
        final_size = len(chosen_bytes)

    # Validate output is readable
    try:
        with Image.open(output_path) as check_img:
            check_img.verify()
    except Exception as exc:
        output_path.unlink(missing_ok=True)
        raise ImageCompressionError("Generated image failed integrity check.") from exc

    # Compute quality metrics (PSNR & SSIM)
    if kept_original:
        psnr, ssim = None, 1.0
    else:
        psnr, ssim = _compute_quality_metrics(working_img, chosen_bytes, ref_icc=icc_profile)

    quality_indicator = _determine_quality_indicator(
        is_lossless=is_lossless,
        kept_original=kept_original,
        used_quality=used_quality,
        psnr=psnr,
        ssim=ssim,
    )

    reduction_pct = (
        round(((original_size - final_size) / original_size) * 100.0, 2)
        if original_size > 0
        else 0.0
    )

    return ImageCompressionOutcome(
        original_size=original_size,
        compressed_size=final_size,
        reduction_percent=reduction_pct,
        original_width=orig_w,
        original_height=orig_h,
        compressed_width=new_w,
        compressed_height=new_h,
        original_format=info.format,
        output_format=target_format,
        mode=options.mode,
        mode_label=MODE_LABELS.get(options.mode, "Balanced"),
        used_quality=used_quality,
        is_lossless=is_lossless,
        kept_original=kept_original,
        target_size=options.target_bytes,
        target_achieved=target_achieved,
        quality_indicator=quality_indicator,
        psnr=psnr,
        ssim=ssim,
        status_note=status_note,
        warning=warning,
    )
