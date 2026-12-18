#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_DIR="$SCRIPT_DIR/venv"
REQ_FILE="$SCRIPT_DIR/requirements.txt"
STAMP_FILE="$VENV_DIR/.deps_installed"
PORT="${PORT:-5000}"
APP_URL="http://127.0.0.1:${PORT}"

echo "=========================================="
echo "  PDF & Image Compressor — Local Web App"
echo "=========================================="

# 1. Check Python 3
if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] Python 3 is not installed."
  echo "Please install Python 3 first (Ubuntu/Debian: sudo apt update && sudo apt install -y python3 python3-venv python3-pip)."
  exit 1
fi

# 2. Check Ghostscript
if ! command -v gs >/dev/null 2>&1; then
  echo "[ERROR] Ghostscript (gs) is not installed."
  echo ""
  echo "PDF Compressor requires Ghostscript for local PDF compression."
  echo "Install it using one of the commands below:"
  echo "  Ubuntu / Debian : sudo apt update && sudo apt install -y ghostscript"
  echo "  Fedora          : sudo dnf install -y ghostscript"
  echo "  Arch Linux      : sudo pacman -S ghostscript"
  echo "  macOS (Homebrew): brew install ghostscript"
  echo ""
  exit 1
fi

echo "[OK] Python: $(python3 --version)"
echo "[OK] Ghostscript: $(gs --version)"

# 3. Create virtual environment if missing
if [ ! -d "$VENV_DIR" ] || [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "[SETUP] Creating Python virtual environment in ./venv ..."
  python3 -m venv "$VENV_DIR"
fi

# 4. Activate virtual environment
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# 5. Install dependencies if needed
if [ ! -f "$STAMP_FILE" ] || [ "$REQ_FILE" -nt "$STAMP_FILE" ]; then
  echo "[SETUP] Installing Python dependencies from requirements.txt ..."
  python -m pip install --upgrade pip --quiet
  python -m pip install -r "$REQ_FILE"
  touch "$STAMP_FILE"
else
  echo "[OK] Python dependencies are up to date."
fi

# 6. Ensure runtime directories exist
mkdir -p "$SCRIPT_DIR/uploads" "$SCRIPT_DIR/outputs" "$SCRIPT_DIR/temp"

# 7. Graceful shutdown handler
SERVER_PID=""
cleanup() {
  echo ""
  echo "[INFO] Stopping PDF Compressor server..."
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill -TERM "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  echo "[INFO] Server stopped cleanly."
}
trap cleanup INT TERM EXIT

# 8. Start Flask server in background and wait until ready
echo "[START] Starting local server at ${APP_URL} ..."
PORT="$PORT" python "$SCRIPT_DIR/app.py" &
SERVER_PID=$!

READY=0
for _ in $(seq 1 40); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "[ERROR] Server exited unexpectedly."
    exit 1
  fi
  if python -c "import urllib.request; urllib.request.urlopen('${APP_URL}/api/health', timeout=1)" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.25
done

if [ "$READY" -ne 1 ]; then
  echo "[ERROR] Server did not become ready at ${APP_URL} in time."
  exit 1
fi

echo ""
echo "------------------------------------------"
echo "  App is running at: ${APP_URL}"
echo "  Press Ctrl+C to stop the server."
echo "------------------------------------------"
echo ""

# 9. Open browser automatically if xdg-open is available
if [ "${NO_BROWSER:-0}" != "1" ] && command -v xdg-open >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  xdg-open "$APP_URL" >/dev/null 2>&1 &
fi

# Keep script attached to the server process
wait "$SERVER_PID"
