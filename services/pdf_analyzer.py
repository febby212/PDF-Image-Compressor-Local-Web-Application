import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pymupdf

logger = logging.getLogger(__name__)


class PDFValidationError(Exception):
    """Base error for invalid or unreadable PDF files."""


class InvalidPDFError(PDFValidationError):
    """Raised when the file is not a valid PDF."""


class CorruptedPDFError(PDFValidationError):
    """Raised when a PDF file appears corrupted."""


class EncryptedPDFError(PDFValidationError):
    """Raised when a PDF is password-protected or encrypted."""


@dataclass
class PDFInfo:
    size_bytes: int
    page_count: int
    image_count: int
    has_text: bool


def has_pdf_magic_header(file_path: Path) -> bool:
    """Verify the file contains a standard %PDF- header near the start."""
    try:
        with open(file_path, "rb") as f:
            header = f.read(1024)
        return b"%PDF-" in header
    except OSError:
        return False


def analyze_pdf(file_path: Path) -> PDFInfo:
    """Validate and inspect a PDF file using PyMuPDF."""
    if not file_path.exists() or not file_path.is_file():
        raise InvalidPDFError("Please upload a valid PDF file.")

    size_bytes = file_path.stat().st_size
    if size_bytes == 0:
        raise CorruptedPDFError("The uploaded PDF appears to be corrupted.")

    if not has_pdf_magic_header(file_path):
        raise InvalidPDFError("Please upload a valid PDF file.")

    doc = None
    try:
        doc = pymupdf.open(str(file_path))
    except Exception as exc:
        logger.warning("PyMuPDF failed to open %s: %s", file_path.name, exc)
        raise CorruptedPDFError("The uploaded PDF appears to be corrupted.") from exc

    try:
        if doc.needs_pass or doc.is_encrypted:
            raise EncryptedPDFError("This PDF is password protected.")

        page_count = doc.page_count
        if page_count <= 0:
            raise CorruptedPDFError("The uploaded PDF appears to be corrupted.")

        image_count = 0
        has_text = False

        # Sample up to 30 pages for fast analysis on very large documents
        sample_limit = min(page_count, 30)
        for i in range(sample_limit):
            page = doc.load_page(i)
            images = page.get_images(full=False)
            image_count += len(images)
            if not has_text:
                text = page.get_text("text")
                if text and text.strip():
                    has_text = True

        # Estimate total images if document was sampled
        if page_count > sample_limit and sample_limit > 0:
            image_count = int(image_count * (page_count / sample_limit))

        return PDFInfo(
            size_bytes=size_bytes,
            page_count=page_count,
            image_count=image_count,
            has_text=has_text,
        )
    except PDFValidationError:
        raise
    except Exception as exc:
        logger.warning("Error reading PDF structure for %s: %s", file_path.name, exc)
        raise CorruptedPDFError("The uploaded PDF appears to be corrupted.") from exc
    finally:
        if doc is not None:
            doc.close()


def validate_compressed_pdf(
    file_path: Path, expected_page_count: Optional[int] = None
) -> bool:
    """Validate that a compressed PDF is readable, intact, and preserves page count."""
    if not file_path.exists() or not file_path.is_file():
        return False

    if file_path.stat().st_size == 0:
        return False

    if not has_pdf_magic_header(file_path):
        return False

    doc = None
    try:
        doc = pymupdf.open(str(file_path))
        if doc.needs_pass or doc.page_count <= 0:
            return False
        if expected_page_count is not None and doc.page_count != expected_page_count:
            logger.warning(
                "Page count mismatch after compression: expected %d, got %d",
                expected_page_count,
                doc.page_count,
            )
            return False

        # Verify first and last page can be loaded without error
        doc.load_page(0)
        if doc.page_count > 1:
            doc.load_page(doc.page_count - 1)
        return True
    except Exception as exc:
        logger.warning("Compressed PDF validation failed for %s: %s", file_path.name, exc)
        return False
    finally:
        if doc is not None:
            doc.close()


def format_file_size(size_bytes: int) -> str:
    """Return a human-readable file size string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.2f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"
