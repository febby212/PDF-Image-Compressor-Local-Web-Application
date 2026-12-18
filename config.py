import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "outputs"
TEMP_DIR = BASE_DIR / "temp"

HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "5000"))

# Maximum upload size in megabytes (configurable via environment variable)
MAX_UPLOAD_SIZE_MB = int(os.environ.get("MAX_UPLOAD_SIZE_MB", "100"))
MAX_CONTENT_LENGTH = MAX_UPLOAD_SIZE_MB * 1024 * 1024

# Minimum allowed target size in bytes (10 KB)
MIN_TARGET_SIZE_BYTES = 10 * 1024

# Automatic cleanup retention time for temporary/session files (seconds)
FILE_RETENTION_SECONDS = int(os.environ.get("FILE_RETENTION_SECONDS", "3600"))
CLEANUP_INTERVAL_SECONDS = 300

# Ghostscript execution timeout per compression attempt (seconds)
GS_TIMEOUT_SECONDS = int(os.environ.get("GS_TIMEOUT_SECONDS", "180"))

# Image Compressor settings
IMAGE_MAX_PIXELS = int(os.environ.get("IMAGE_MAX_PIXELS", "100000000"))
IMAGE_MIN_JPEG_QUALITY = int(os.environ.get("IMAGE_MIN_JPEG_QUALITY", "85"))
IMAGE_MIN_WEBP_QUALITY = int(os.environ.get("IMAGE_MIN_WEBP_QUALITY", "85"))
IMAGE_MIN_TARGET_SIZE_BYTES = 5 * 1024
IMAGE_COMPRESSION_TIMEOUT_SECONDS = int(
    os.environ.get("IMAGE_COMPRESSION_TIMEOUT_SECONDS", "60")
)
IMAGE_MAX_BATCH_FILES = int(os.environ.get("IMAGE_MAX_BATCH_FILES", "30"))
