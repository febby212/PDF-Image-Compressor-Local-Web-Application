# PDF & Image Compressor — Local Web Application

A modern, privacy-first **PDF & Image Compressor** web application that runs 100% locally on your computer. Compress PDFs to an exact target file size with an adaptive Ghostscript engine, or batch-compress images with quality-first controls and an interactive before/after comparison viewer.

No cloud uploads, no external APIs, and only **one command** (`./run.sh`) to start.

---

## Key Features

### PDF Compressor
- **Drag-and-Drop PDF Upload**: Click or drag a PDF to upload, with instant validation, file size, and page count inspection.
- **Custom Target File Size**: Enter any custom target size in **KB** or **MB**, or use quick presets (`100 KB`, `200 KB`, `500 KB`, `1 MB`, `2 MB`, `5 MB`).
- **Adaptive Compression Engine**: Runs multi-pass Ghostscript compression from the original PDF (never re-compressing prior outputs), selects the highest-quality candidate that meets your target, and validates every output file with PyMuPDF.
- **Real-Time Progress Tracking**: Background worker jobs with live progress polling.
- **Automatic Download & Visual Comparison**: Automatically downloads `<name>_compressed.pdf` when ready, with a manual download button and before/after size comparison.

### Image Compressor
- **Batch Upload**: Drag and drop or browse multiple images at once (default up to 30 files per batch) supporting **JPG, JPEG, PNG, WEBP, and BMP**.
- **Quality-First Modes**:
  - **Maximum Quality**: Prioritizes visual fidelity (`Q95` for JPEG/WebP, lossless PNG).
  - **Balanced** *(Default)*: Best balance of sharp visuals and smaller file size (`Q90–92`, optimized PNG).
  - **Smaller File**: Stronger size reduction (`Q85–88`) while protecting clarity.
- **Flexible Format & Privacy Options**:
  - Keep **Original** format (transparent PNGs are never converted to JPEG) or convert to **WebP** (with optional **WebP Lossless**).
  - Optional **PNG quantization** for smaller PNGs while preserving transparency.
  - **GPS metadata removal** (enabled by default) while preserving ICC color profiles.
- **Optional Target File Size**: Adaptive quality search (KB/MB or presets `200 KB`, `500 KB`, `1 MB`, `2 MB`) with safe minimum quality protection (`>= 85` by default).
- **Optional Resize**: Set Max Width and/or Max Height with aspect-ratio preservation (never upscales smaller images).
- **Interactive Before / After Preview**: Inspect results with **Before / After Slider**, **Side-by-Side**, and **Toggle** (Spacebar) modes plus zoom controls (`Fit`, `100%`, `200%`, zoom in/out).
- **Single & Batch Downloads**: Download individual compressed images or grab everything at once via **Download All (ZIP)**.

### Local & Secure
- Runs exclusively on `127.0.0.1`, uses UUID internal filenames, protects against decompression bombs, validates file integrity, and automatically cleans up temporary files in the background.

---

## Technology Stack

- **Backend**: Python 3, Flask, Ghostscript (`gs`), PyMuPDF (`fitz`), Pillow (`PIL`)
- **Frontend**: HTML5, CSS3, Vanilla JavaScript (Fetch API)
- **Runtime**: Python `venv` + single-command `run.sh` launcher

---

## Requirements

- Linux / Ubuntu (recommended)
- **Python 3** (with `python3-venv` and `pip`)
- **Ghostscript** (`gs`) — required for PDF compression

### Installing Ghostscript

```bash
# Ubuntu / Debian
sudo apt update && sudo apt install -y ghostscript

# Fedora
sudo dnf install -y ghostscript

# Arch Linux
sudo pacman -S ghostscript

# macOS (Homebrew)
brew install ghostscript
```

Verify the installation:

```bash
gs --version
```

---

## Quick Start

Make `run.sh` executable (first time only) and run it:

```bash
chmod +x run.sh
./run.sh
```

What `run.sh` does automatically:
1. Checks that Python 3 and Ghostscript are installed.
2. Creates a local `venv` (only if not already created).
3. Installs dependencies from `requirements.txt` (only when needed).
4. Starts the Flask server at `http://127.0.0.1:5000`.
5. Opens your browser automatically via `xdg-open` (if available).

Press `Ctrl+C` in the terminal to stop the server cleanly.

---

## Configuration (Environment Variables)

You can customize behavior when starting `./run.sh`:

```bash
PORT=5050 MAX_UPLOAD_SIZE_MB=200 ./run.sh
```

| Variable | Default | Description |
|---|---|---|
| `PORT` | `5000` | Local server port |
| `NO_BROWSER` | `0` | Set to `1` to prevent auto-opening the browser |
| `MAX_UPLOAD_SIZE_MB` | `100` | Maximum upload size in MB |
| `FILE_RETENTION_SECONDS` | `3600` | Retention time before background cleanup removes temporary files |
| `GS_TIMEOUT_SECONDS` | `180` | Ghostscript timeout per PDF compression attempt |
| `IMAGE_MAX_BATCH_FILES` | `30` | Maximum number of images per batch |
| `IMAGE_MIN_JPEG_QUALITY` | `85` | Minimum JPEG quality floor during target-size search |
| `IMAGE_MIN_WEBP_QUALITY` | `85` | Minimum WebP quality floor during target-size search |
| `IMAGE_MAX_PIXELS` | `100000000` | Maximum allowed image pixel count (decompression bomb guard) |
| `IMAGE_COMPRESSION_TIMEOUT_SECONDS` | `60` | Timeout per image compression job |

---

## How to Use

### Compressing a PDF
1. Open the **PDF Compressor** tab.
2. **Upload a PDF** by dragging it into the drop zone or clicking to browse.
3. **Set your Target Size** by typing a custom number (`KB` or `MB`) or clicking a quick preset.
4. Click **Compress PDF** and watch real-time progress.
5. Once complete, `<original>_compressed.pdf` downloads automatically (or click **Download Compressed PDF** manually).

### Compressing Images
1. Switch to the **Image Compressor** tab.
2. **Upload one or more images** (`JPG`, `JPEG`, `PNG`, `WEBP`, `BMP`).
3. Choose a **Compression Mode** (`Maximum Quality`, `Balanced`, or `Smaller File`), **Output Format** (`Original` or `WebP`), and any optional settings (PNG quantization, GPS removal, custom target size, or resize).
4. Click **Compress Images**.
5. Compare results in the **Before / After** modal, then download individual files or click **Download All (ZIP)**.

---

## How Compression Works

### PDF Target-Size Engine
1. **Inspects** the original PDF (file size, page count, embedded images).
2. **Selects an informed starting level** based on the ratio between target size and original size.
3. **Tests Ghostscript profiles** always from the **original PDF** to avoid generational quality loss.
4. **Maximizes quality**: If the initial attempt meets your target, the engine checks higher-quality levels to keep the PDF as crisp as possible while staying under target.
5. **Validates integrity**: Every candidate is verified with PyMuPDF to ensure it is readable and preserves the exact page count.
6. **Best-effort fallback**: If the target cannot be achieved, the engine returns the smallest valid version created and explains why.

### Image Quality-First Engine
1. **Analyzes** each image independently (format, dimensions, transparency, ICC profile, EXIF/GPS metadata).
2. **Preserves fidelity**: Applies EXIF orientation, keeps ICC color profiles, protects transparency, and avoids upscaling when resizing.
3. **Optimizes safely**: Uses format-appropriate encoding (Pillow) and, when a target size is set, searches for the highest quality that fits the target without dropping below the configured minimum quality floor.

---

## Limitations

- **Text-only or already-compressed PDFs** cannot always be shrunk dramatically because text and vector graphics are already compact.
- **Extremely small targets** (e.g., 50 KB for a 50-page scanned book) may not be physically achievable without corrupting the document. The app will never return a broken file just to hit a number.
- **Password-protected PDFs** are rejected with a clear message; the app does not attempt to bypass PDF encryption.
- **Already-optimized images** may see minimal size reduction; the engine will keep the original if compression does not reduce size.

---

## Troubleshooting

| Issue | Solution |
|---|---|
| `Ghostscript is not installed.` | Install Ghostscript: `sudo apt update && sudo apt install -y ghostscript` |
| `python3-venv` error when creating `venv` | Install venv support: `sudo apt install -y python3-venv` |
| `This PDF is password protected.` | Unlock/decrypt the PDF with your PDF viewer before compressing. |
| `The uploaded PDF appears to be corrupted.` | Try re-exporting or printing the document to a new PDF first. |
| Automatic download did not trigger | Your browser may block automatic downloads; click the download button manually. |
| Port 5000 already in use | Run on another port: `PORT=5050 ./run.sh` |
