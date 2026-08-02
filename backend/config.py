"""Runtime paths and conversion thresholds."""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = PACKAGE_DIR / "frontend"


def _resolve_data_dir() -> Path:
    """Pick the directory where uploads and conversion output live.

    An installed copy must never write into site-packages, so the default
    follows the XDG data spec. Set SAHAF_DATA_DIR to keep the files somewhere
    else, e.g. next to the book you are converting.
    """
    override = os.environ.get("SAHAF_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()

    xdg_home = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_home).expanduser() if xdg_home else Path.home() / ".local" / "share"
    return (base / "sahaf").resolve()


DATA_DIR = _resolve_data_dir()
UPLOAD_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "outputs"

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_SIZE_MB = 200
UPLOAD_CHUNK_SIZE = 1024 * 1024  # Read uploads 1 MB at a time
POLL_INTERVAL_SEC = 2
ALLOWED_EXTENSIONS = {".pdf", ".epub"}

# Classifier thresholds
MIN_TEXT_LENGTH = 50          # Minimum characters per page to count as digital
IMAGE_COVERAGE_THRESHOLD = 0.80  # 80% image coverage → scanned
