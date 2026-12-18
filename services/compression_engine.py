import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

import config
from services.pdf_analyzer import (
    PDFInfo,
    analyze_pdf,
    format_file_size,
    validate_compressed_pdf,
)

logger = logging.getLogger(__name__)


class CompressionError(Exception):
    """Raised when PDF compression fails."""


class GhostscriptNotFoundError(CompressionError):
    """Raised when Ghostscript is not installed or not in PATH."""


@dataclass(frozen=True)
class CompressionLevel:
    level: int
    name: str
    dpi: int
    mono_dpi: int
    jpeg_quality: int
    pdf_settings: str


# Ordered from highest quality (lightest compression) to most aggressive.
COMPRESSION_LEVELS: List[CompressionLevel] = [
    CompressionLevel(1, "Light (200 DPI, Q85)", 200, 300, 85, "/printer"),
    CompressionLevel(2, "Balanced (150 DPI, Q80)", 150, 200, 80, "/ebook"),
    CompressionLevel(3, "Strong (120 DPI, Q72)", 120, 150, 72, "/ebook"),
    CompressionLevel(4, "Aggressive (96 DPI, Q62)", 96, 120, 62, "/screen"),
    CompressionLevel(5, "Very Aggressive (72 DPI, Q50)", 72, 96, 50, "/screen"),
    CompressionLevel(6, "Maximum (56 DPI, Q38)", 56, 72, 38, "/screen"),
]


@dataclass
class CandidateResult:
    level: CompressionLevel
    path: Path
    size_bytes: int


@dataclass
class CompressionOutcome:
    output_path: Path
    original_size: int
    compressed_size: int
    target_size: int
    reduction_percent: float
    target_achieved: bool
    used_level: str
    attempts_made: int
    status_note: str
    page_count: int


ProgressCallback = Callable[[str, int, str, int, int, str], None]


def is_ghostscript_available() -> bool:
    return shutil.which("gs") is not None


def _build_gs_command(
    input_path: Path, output_path: Path, level: CompressionLevel
) -> List[str]:
    """Construct Ghostscript arguments preserving text/vectors while optimizing images."""
    return [
        "gs",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.5",
        f"-dPDFSETTINGS={level.pdf_settings}",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        "-dSAFER",
        # Optimize fonts and duplicate resources
        "-dCompressFonts=true",
        "-dSubsetFonts=true",
        "-dEmbedAllFonts=true",
        "-dDetectDuplicateImages=true",
        "-dOptimize=true",
        # Downsample and recompress color images
        "-dDownsampleColorImages=true",
        "-dColorImageDownsampleType=/Bicubic",
        f"-dColorImageResolution={level.dpi}",
        "-dColorImageDownsampleThreshold=1.0",
        "-dAutoFilterColorImages=false",
        "-dColorImageFilter=/DCTEncode",
        # Downsample and recompress grayscale images
        "-dDownsampleGrayImages=true",
        "-dGrayImageDownsampleType=/Bicubic",
        f"-dGrayImageResolution={level.dpi}",
        "-dGrayImageDownsampleThreshold=1.0",
        "-dAutoFilterGrayImages=false",
        "-dGrayImageFilter=/DCTEncode",
        # Downsample monochrome images
        "-dDownsampleMonoImages=true",
        "-dMonoImageDownsampleType=/Subsample",
        f"-dMonoImageResolution={level.mono_dpi}",
        "-dMonoImageDownsampleThreshold=1.0",
        # JPEG quality and color space optimization
        f"-dJPEGQ={level.jpeg_quality}",
        "-dConvertCMYKImagesToRGB=true",
        f"-sOutputFile={output_path}",
        str(input_path),
    ]


def _choose_initial_level_index(original_size: int, target_size: int) -> int:
    """Pick an informed starting level based on target-to-original ratio."""
    if original_size <= 0:
        return 0
    ratio = target_size / original_size
    if ratio >= 0.70:
        return 0  # Level 1
    if ratio >= 0.45:
        return 1  # Level 2
    if ratio >= 0.25:
        return 2  # Level 3
    if ratio >= 0.12:
        return 3  # Level 4
    return 4  # Level 5


def _run_ghostscript_attempt(
    input_path: Path,
    candidate_path: Path,
    level: CompressionLevel,
    expected_pages: int,
) -> Optional[CandidateResult]:
    """Run one Ghostscript pass against the original PDF and validate the result."""
    cmd = _build_gs_command(input_path, candidate_path, level)
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=config.GS_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Ghostscript timed out at level %d", level.level)
        candidate_path.unlink(missing_ok=True)
        return None
    except FileNotFoundError as exc:
        raise GhostscriptNotFoundError(
            "Ghostscript is not installed. Please install it first."
        ) from exc
    except Exception as exc:
        logger.warning("Ghostscript execution error at level %d: %s", level.level, exc)
        candidate_path.unlink(missing_ok=True)
        return None

    if proc.returncode != 0:
        stderr_text = proc.stderr.decode("utf-8", errors="replace").strip()
        logger.warning(
            "Ghostscript exited with code %d at level %d: %s",
            proc.returncode,
            level.level,
            stderr_text[:400],
        )
        candidate_path.unlink(missing_ok=True)
        return None

    if not validate_compressed_pdf(candidate_path, expected_page_count=expected_pages):
        logger.warning(
            "Candidate at level %d failed PDF validation; discarding.", level.level
        )
        candidate_path.unlink(missing_ok=True)
        return None

    size_bytes = candidate_path.stat().st_size
    return CandidateResult(level=level, path=candidate_path, size_bytes=size_bytes)


def compress_pdf_to_target(
    input_path: Path,
    output_path: Path,
    temp_dir: Path,
    target_bytes: int,
    pdf_info: Optional[PDFInfo] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> CompressionOutcome:
    """
    Adaptively compress a PDF towards target_bytes using Ghostscript.

    Always compresses from the original input_path (never re-compresses outputs),
    validates every candidate, and chooses the highest-quality valid candidate
    that meets target_bytes (or the smallest valid candidate if target cannot be met).
    """
    if not is_ghostscript_available():
        raise GhostscriptNotFoundError(
            "Ghostscript is not installed. Please install it first."
        )

    def _emit(
        status: str,
        progress: int,
        message: str,
        attempt: int = 0,
        total: int = len(COMPRESSION_LEVELS),
        level_label: str = "",
    ) -> None:
        if progress_cb:
            progress_cb(status, progress, message, attempt, total, level_label)

    _emit("analyzing", 8, "Analyzing PDF...", 0, len(COMPRESSION_LEVELS), "")
    info = pdf_info or analyze_pdf(input_path)
    original_size = info.size_bytes
    expected_pages = info.page_count

    temp_dir.mkdir(parents=True, exist_ok=True)
    candidates: Dict[int, CandidateResult] = {}
    attempts_made = 0
    max_levels = len(COMPRESSION_LEVELS)

    def _try_level(idx: int, step_hint: str) -> Optional[CandidateResult]:
        nonlocal attempts_made
        if idx in candidates:
            return candidates[idx]
        level = COMPRESSION_LEVELS[idx]
        attempts_made += 1
        # Map progress smoothly between 18% and 82%
        pct = min(82, 18 + int((attempts_made / max_levels) * 64))
        _emit(
            "optimizing" if attempts_made > 1 else "compressing",
            pct,
            step_hint,
            attempts_made,
            max_levels,
            level.name,
        )
        candidate_file = temp_dir / f"candidate_l{level.level}.pdf"
        res = _run_ghostscript_attempt(input_path, candidate_file, level, expected_pages)
        if res is not None:
            candidates[idx] = res
        return res

    start_idx = _choose_initial_level_index(original_size, target_bytes)

    # Run initial informed attempt
    first = _try_level(start_idx, "Compressing PDF...")

    if first is not None and first.size_bytes <= target_bytes:
        # Target achieved! Try higher-quality levels (lower index) to maximize quality
        # while still staying at or below target_bytes.
        for idx in range(start_idx - 1, -1, -1):
            higher_q = _try_level(idx, "Optimizing images for higher quality...")
            if higher_q is None or higher_q.size_bytes > target_bytes:
                break
    else:
        # Target not yet achieved (or initial attempt failed). Step toward more aggressive levels.
        for idx in range(start_idx + 1, max_levels):
            more_aggr = _try_level(idx, "Optimizing images...")
            if more_aggr is not None and more_aggr.size_bytes <= target_bytes:
                break

        # If starting level failed and we still have no valid candidates, also try lighter levels
        if not candidates:
            for idx in range(start_idx - 1, -1, -1):
                _try_level(idx, "Compressing PDF...")

    _emit(
        "evaluating",
        90,
        "Evaluating compression result...",
        attempts_made,
        max_levels,
        "",
    )

    if not candidates:
        raise CompressionError("Compression failed. Please try another PDF.")

    # Separate candidates that meet the target from those that do not
    meeting_target = [c for c in candidates.values() if c.size_bytes <= target_bytes]

    chosen: Optional[CandidateResult] = None
    target_achieved = False
    used_original_fallback = False

    if meeting_target:
        # Pick highest quality (lowest level number) that meets target
        chosen = min(meeting_target, key=lambda c: c.level.level)
        target_achieved = True
    else:
        # Pick the smallest valid candidate
        chosen = min(candidates.values(), key=lambda c: c.size_bytes)
        target_achieved = False

    # Never return a file larger than the original if original already satisfies target
    # or if compression actually inflated the PDF.
    if chosen.size_bytes >= original_size:
        shutil.copy2(input_path, output_path)
        used_original_fallback = True
        final_size = original_size
        target_achieved = original_size <= target_bytes
        used_level_label = "Original preserved (already optimal)"
    else:
        shutil.move(str(chosen.path), str(output_path))
        final_size = chosen.size_bytes
        used_level_label = chosen.level.name

    # Final validation of output file
    if not validate_compressed_pdf(output_path, expected_page_count=expected_pages):
        output_path.unlink(missing_ok=True)
        raise CompressionError("The compressed file could not be validated.")

    # Clean up remaining candidate files immediately
    for cand in candidates.values():
        if cand.path.exists() and cand.path != output_path:
            cand.path.unlink(missing_ok=True)

    reduction_percent = (
        max(0.0, ((original_size - final_size) / original_size) * 100.0)
        if original_size > 0
        else 0.0
    )

    if target_achieved:
        if used_original_fallback:
            status_note = (
                "Your PDF was already within the requested target size, so the original quality was preserved."
            )
        else:
            status_note = "Target Successfully Achieved!"
    else:
        status_note = (
            f"The requested target size ({format_file_size(target_bytes)}) could not be achieved. "
            f"The smallest valid version created is {format_file_size(final_size)}. "
            "Text-heavy or already-optimized PDFs may have limited further compression potential."
        )

    _emit("completed", 100, "Compression complete!", attempts_made, max_levels, used_level_label)

    return CompressionOutcome(
        output_path=output_path,
        original_size=original_size,
        compressed_size=final_size,
        target_size=target_bytes,
        reduction_percent=round(reduction_percent, 2),
        target_achieved=target_achieved,
        used_level=used_level_label,
        attempts_made=attempts_made,
        status_note=status_note,
        page_count=expected_pages,
    )
