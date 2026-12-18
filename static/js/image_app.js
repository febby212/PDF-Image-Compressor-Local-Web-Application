(() => {
  "use strict";

  const MIN_IMG_TARGET_BYTES = 5 * 1024;
  const POLL_INTERVAL_MS = 350;
  const VALID_EXTS = [".jpg", ".jpeg", ".png", ".webp", ".bmp"];

  const state = {
    files: [], // Uploaded image metadata objects
    mode: "balanced",
    outputFormat: "original",
    targetUnit: "MB",
    jobId: null,
    isUploading: false,
    isCompressing: false,
    pollTimer: null,
    resultsByFileId: {},

    // Comparison modal state
    cmpItem: null,
    cmpView: "slider", // "slider" | "side" | "toggle"
    cmpZoom: "fit", // "fit" | number (percent, e.g. 50, 100, 150, 200)
    cmpToggleShowOriginal: false,
    cmpNaturalWidth: 0,
    cmpNaturalHeight: 0,
  };

  const maxUploadMB = Number(document.body.dataset.maxUploadMb || "100");

  // Feature Tab Elements
  const tabPdfBtn = document.getElementById("tabPdfBtn");
  const tabImageBtn = document.getElementById("tabImageBtn");
  const pdfWorkspace = document.getElementById("pdfWorkspace");
  const imageWorkspace = document.getElementById("imageWorkspace");

  // Image Compressor DOM Elements
  const el = {
    setupView: document.getElementById("imgSetupView"),
    processingView: document.getElementById("imgProcessingView"),
    resultView: document.getElementById("imgResultView"),

    dropZone: document.getElementById("imgDropZone"),
    fileInput: document.getElementById("imgFileInput"),
    uploadingState: document.getElementById("imgUploadingState"),
    fileListWrap: document.getElementById("imgFileListWrap"),
    queueSummary: document.getElementById("imgQueueSummary"),
    fileList: document.getElementById("imgFileList"),
    addMoreBtn: document.getElementById("imgAddMoreBtn"),
    clearAllBtn: document.getElementById("imgClearAllBtn"),

    modeCards: document.querySelectorAll(".mode-card"),
    formatBtns: document.querySelectorAll(".img-format-btn"),
    webpLosslessWrap: document.getElementById("webpLosslessWrap"),
    webpLosslessCheck: document.getElementById("imgWebpLossless"),
    pngQuantWrap: document.getElementById("pngQuantWrap"),
    allowPngQuantCheck: document.getElementById("imgAllowPngQuant"),
    stripGpsCheck: document.getElementById("imgStripGps"),

    enableTargetCheck: document.getElementById("imgEnableTarget"),
    targetFields: document.getElementById("imgTargetFields"),
    targetSizeInput: document.getElementById("imgTargetSizeInput"),
    targetHint: document.getElementById("imgTargetHint"),
    unitBtns: document.querySelectorAll(".img-unit-btn"),
    presetChips: document.querySelectorAll(".img-preset-chip"),

    enableResizeCheck: document.getElementById("imgEnableResize"),
    resizeFields: document.getElementById("imgResizeFields"),
    resizeWidthInput: document.getElementById("imgResizeWidth"),
    resizeHeightInput: document.getElementById("imgResizeHeight"),
    maintainAspectCheck: document.getElementById("imgMaintainAspect"),

    compressBtn: document.getElementById("imgCompressBtn"),

    progressStatus: document.getElementById("imgProgressStatus"),
    progressDetail: document.getElementById("imgProgressDetail"),
    progressPercent: document.getElementById("imgProgressPercent"),
    progressBarTrack: document.getElementById("imgProgressBarTrack"),
    progressBarFill: document.getElementById("imgProgressBarFill"),
    progressCount: document.getElementById("imgProgressCount"),
    progressCurrent: document.getElementById("imgProgressCurrent"),
    progressList: document.getElementById("imgProgressList"),

    summaryBanner: document.getElementById("imgSummaryBanner"),
    summaryHeadline: document.getElementById("imgSummaryHeadline"),
    summaryNote: document.getElementById("imgSummaryNote"),
    totalOrig: document.getElementById("imgTotalOrig"),
    totalComp: document.getElementById("imgTotalComp"),
    totalSaved: document.getElementById("imgTotalSaved"),
    downloadAllBtn: document.getElementById("imgDownloadAllBtn"),
    compressAnotherBtn: document.getElementById("imgCompressAnotherBtn"),
    resultsList: document.getElementById("imgResultsList"),

    toastContainer: document.getElementById("toastContainer"),

    // Comparison Modal
    compareModal: document.getElementById("compareModal"),
    compareBackdrop: document.getElementById("compareBackdrop"),
    compareCloseBtn: document.getElementById("compareCloseBtn"),
    compareModalTitle: document.getElementById("compareModalTitle"),
    compareModalMeta: document.getElementById("compareModalMeta"),
    compareModeBtns: document.querySelectorAll(".compare-mode-btn"),
    zoomOutBtn: document.getElementById("zoomOutBtn"),
    zoomInBtn: document.getElementById("zoomInBtn"),
    zoomPresetBtns: document.querySelectorAll(".zoom-preset-btn"),
    zoomLabel: document.getElementById("zoomLabel"),
    cmpOrigStats: document.getElementById("cmpOrigStats"),
    cmpCompStats: document.getElementById("cmpCompStats"),
    compareToggleBar: document.getElementById("compareToggleBar"),
    cmpShowOrigBtn: document.getElementById("cmpShowOrigBtn"),
    cmpShowCompBtn: document.getElementById("cmpShowCompBtn"),
    compareViewport: document.getElementById("compareViewport"),
    compareSliderStage: document.getElementById("compareSliderStage"),
    cmpSliderCompImg: document.getElementById("cmpSliderCompImg"),
    cmpSliderOverlay: document.getElementById("cmpSliderOverlay"),
    cmpSliderOrigImg: document.getElementById("cmpSliderOrigImg"),
    cmpSliderHandle: document.getElementById("cmpSliderHandle"),
    cmpSliderRange: document.getElementById("cmpSliderRange"),
    compareSideStage: document.getElementById("compareSideStage"),
    cmpSideOrigScroll: document.getElementById("cmpSideOrigScroll"),
    cmpSideCompScroll: document.getElementById("cmpSideCompScroll"),
    cmpSideOrigImg: document.getElementById("cmpSideOrigImg"),
    cmpSideCompImg: document.getElementById("cmpSideCompImg"),
    compareToggleStage: document.getElementById("compareToggleStage"),
    cmpToggleImg: document.getElementById("cmpToggleImg"),
    cmpToggleBadge: document.getElementById("cmpToggleBadge"),
  };

  if (!tabPdfBtn || !tabImageBtn || !el.dropZone) return;

  // =========================================================================
  // Tab Navigation
  // =========================================================================
  function switchTab(tab) {
    const isImage = tab === "image";
    tabPdfBtn.classList.toggle("active", !isImage);
    tabPdfBtn.setAttribute("aria-selected", String(!isImage));
    tabImageBtn.classList.toggle("active", isImage);
    tabImageBtn.setAttribute("aria-selected", String(isImage));

    pdfWorkspace.classList.toggle("hidden", isImage);
    imageWorkspace.classList.toggle("hidden", !isImage);

    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", isImage ? "#image" : "#pdf");
    }
  }

  tabPdfBtn.addEventListener("click", () => switchTab("pdf"));
  tabImageBtn.addEventListener("click", () => switchTab("image"));
  if (window.location.hash === "#image") {
    switchTab("image");
  }

  // =========================================================================
  // Helpers
  // =========================================================================
  function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${
      type === "error" ? "toast-error" : type === "success" ? "toast-success" : ""
    }`;
    toast.setAttribute("role", "alert");

    const text = document.createElement("span");
    text.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.className = "toast-close";
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "\u00d7";
    closeBtn.addEventListener("click", () => toast.remove());

    toast.appendChild(text);
    toast.appendChild(closeBtn);
    el.toastContainer.appendChild(toast);

    window.setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, 5500);
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function showImageView(viewName) {
    el.setupView.classList.toggle("hidden", viewName !== "setup");
    el.processingView.classList.toggle("hidden", viewName !== "processing");
    el.resultView.classList.toggle("hidden", viewName !== "result");
  }

  function getTargetBytes() {
    if (!el.enableTargetCheck.checked) return null;
    const raw = el.targetSizeInput.value.trim();
    if (!raw) return NaN;
    const val = Number(raw);
    if (!Number.isFinite(val) || val <= 0) return NaN;
    const mult = state.targetUnit === "KB" ? 1024 : 1024 * 1024;
    return Math.round(val * mult);
  }

  function updatePresetHighlight() {
    const currentVal = Number(el.targetSizeInput.value);
    el.presetChips.forEach((chip) => {
      const match =
        chip.dataset.unit === state.targetUnit &&
        Number(chip.dataset.value) === currentVal;
      chip.classList.toggle("active", match);
    });
  }

  function updateConditionalSettings() {
    el.webpLosslessWrap.classList.toggle("hidden", state.outputFormat !== "webp");
    el.pngQuantWrap.classList.toggle("hidden", state.outputFormat === "webp");
  }

  function validateForm() {
    let valid = state.files.length > 0 && !state.isUploading && !state.isCompressing;

    el.targetSizeInput.classList.remove("input-invalid");
    el.targetHint.classList.remove("hint-error", "hint-warning");

    if (el.enableTargetCheck.checked) {
      const targetBytes = getTargetBytes();
      if (Number.isNaN(targetBytes) || targetBytes === null) {
        valid = false;
        el.targetSizeInput.classList.add("input-invalid");
        el.targetHint.classList.add("hint-error");
        el.targetHint.textContent = "Please enter a valid positive number.";
      } else if (targetBytes < MIN_IMG_TARGET_BYTES) {
        valid = false;
        el.targetSizeInput.classList.add("input-invalid");
        el.targetHint.classList.add("hint-error");
        el.targetHint.textContent = "Minimum target size for images is 5 KB.";
      } else {
        el.targetHint.textContent =
          "System selects the highest quality that fits your target without degrading visual clarity.";
      }
    }

    el.compressBtn.disabled = !valid;
  }

  // =========================================================================
  // Upload & Queue Rendering
  // =========================================================================
  async function handleImageFiles(fileList) {
    if (!fileList || fileList.length === 0) return;

    const validFiles = [];
    for (const f of Array.from(fileList)) {
      const lower = f.name.toLowerCase();
      const hasValidExt = VALID_EXTS.some((ext) => lower.endsWith(ext));
      if (!hasValidExt) {
        showToast(
          `"${f.name}" is not a supported image format (JPG, JPEG, PNG, WEBP, BMP).`,
          "error"
        );
        continue;
      }
      if (f.size > maxUploadMB * 1024 * 1024) {
        showToast(
          `"${f.name}" exceeds the ${maxUploadMB} MB limit.`,
          "error"
        );
        continue;
      }
      validFiles.push(f);
    }

    if (validFiles.length === 0) {
      el.fileInput.value = "";
      return;
    }

    state.isUploading = true;
    el.uploadingState.classList.remove("hidden");
    validateForm();

    const formData = new FormData();
    validFiles.forEach((f) => formData.append("files", f));

    try {
      const resp = await fetch("/api/image/upload", {
        method: "POST",
        body: formData,
      });
      const data = await resp.json().catch(() => ({}));

      if (Array.isArray(data.errors) && data.errors.length > 0) {
        data.errors.forEach((e) =>
          showToast(`${e.filename}: ${e.error}`, "error")
        );
      }

      if (!resp.ok || !data.success) {
        if (!data.errors || data.errors.length === 0) {
          throw new Error(data.error || "Failed to upload images.");
        }
        return;
      }

      if (Array.isArray(data.files)) {
        state.files.push(...data.files);
      }
      renderFileQueue();
    } catch (err) {
      showToast(err.message || "Failed to upload images.", "error");
    } finally {
      state.isUploading = false;
      el.uploadingState.classList.add("hidden");
      el.fileInput.value = "";
      validateForm();
    }
  }

  function renderFileQueue() {
    el.fileList.innerHTML = "";

    if (state.files.length === 0) {
      el.fileListWrap.classList.add("hidden");
      el.dropZone.classList.remove("hidden");
      validateForm();
      return;
    }

    el.dropZone.classList.add("hidden");
    el.fileListWrap.classList.remove("hidden");

    const totalBytes = state.files.reduce((sum, f) => sum + (f.size_bytes || 0), 0);
    const countWord = state.files.length === 1 ? "image" : "images";
    el.queueSummary.textContent = `${state.files.length} ${countWord} selected (${formatBytes(
      totalBytes
    )})`;

    state.files.forEach((file) => {
      const card = document.createElement("div");
      card.className = "file-card";

      const left = document.createElement("div");
      left.className = "file-card-left";

      const thumbBox = document.createElement("div");
      thumbBox.className = "img-thumb-box checkerboard";
      const thumbImg = document.createElement("img");
      thumbImg.src = file.preview_url;
      thumbImg.alt = file.filename;
      thumbImg.loading = "lazy";
      thumbBox.appendChild(thumbImg);

      const meta = document.createElement("div");
      meta.className = "file-meta";

      const nameEl = document.createElement("p");
      nameEl.className = "file-name";
      nameEl.textContent = file.filename;
      nameEl.title = file.filename;

      const tags = document.createElement("div");
      tags.className = "file-tags";

      const fmtTag = document.createElement("span");
      fmtTag.className = "tag";
      fmtTag.textContent = file.format;
      tags.appendChild(fmtTag);

      const sizeTag = document.createElement("span");
      sizeTag.className = "tag";
      sizeTag.textContent = file.size_formatted;
      tags.appendChild(sizeTag);

      const resTag = document.createElement("span");
      resTag.className = "tag";
      resTag.textContent = file.resolution;
      tags.appendChild(resTag);

      if (file.has_transparency) {
        const alphaTag = document.createElement("span");
        alphaTag.className = "tag";
        alphaTag.textContent = "Alpha";
        tags.appendChild(alphaTag);
      }

      meta.appendChild(nameEl);
      meta.appendChild(tags);
      left.appendChild(thumbBox);
      left.appendChild(meta);

      const actions = document.createElement("div");
      actions.className = "file-card-actions";

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-danger-ghost btn-sm";
      removeBtn.textContent = "Remove";
      removeBtn.addEventListener("click", () => removeSingleFile(file.file_id));
      actions.appendChild(removeBtn);

      card.appendChild(left);
      card.appendChild(actions);
      el.fileList.appendChild(card);
    });

    validateForm();
  }

  async function removeSingleFile(fileId) {
    state.files = state.files.filter((f) => f.file_id !== fileId);
    renderFileQueue();
    try {
      await fetch(`/api/image/file/${encodeURIComponent(fileId)}`, {
        method: "DELETE",
      });
    } catch {
      // Best-effort cleanup
    }
  }

  async function clearAllFiles() {
    const ids = state.files.map((f) => f.file_id);
    state.files = [];
    renderFileQueue();
    if (ids.length > 0 || state.jobId) {
      await sendImageReset(ids, state.jobId);
      state.jobId = null;
    }
  }

  async function sendImageReset(fileIds, jobId) {
    try {
      await fetch("/api/image/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_ids: fileIds, job_id: jobId }),
      });
    } catch {
      // Best-effort cleanup
    }
  }

  // =========================================================================
  // Compression & Polling
  // =========================================================================
  async function startImageCompression() {
    if (state.files.length === 0 || state.isCompressing) return;

    const payload = {
      file_ids: state.files.map((f) => f.file_id),
      mode: state.mode,
      output_format: state.outputFormat,
      webp_lossless: el.webpLosslessCheck.checked,
      allow_png_quantization: el.allowPngQuantCheck.checked,
      strip_gps: el.stripGpsCheck.checked,
    };

    if (el.enableTargetCheck.checked) {
      const targetBytes = getTargetBytes();
      if (Number.isNaN(targetBytes) || targetBytes < MIN_IMG_TARGET_BYTES) {
        validateForm();
        return;
      }
      payload.target_size = Number(el.targetSizeInput.value.trim());
      payload.target_unit = state.targetUnit;
    }

    if (el.enableResizeCheck.checked) {
      const w = el.resizeWidthInput.value.trim();
      const h = el.resizeHeightInput.value.trim();
      if (w || h) {
        payload.resize = {
          enabled: true,
          width: w ? Number(w) : null,
          height: h ? Number(h) : null,
          maintain_aspect: el.maintainAspectCheck.checked,
        };
      }
    }

    state.isCompressing = true;
    el.compressBtn.disabled = true;
    showImageView("processing");
    updateProgressUI({
      progress: 2,
      message: "Starting image compression...",
      processed_count: 0,
      total_count: state.files.length,
      current_file: state.files[0].filename,
      items: state.files.map((f) => ({
        original_filename: f.filename,
        status: "queued",
      })),
    });

    try {
      const resp = await fetch("/api/image/compress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));

      if (!resp.ok || !data.success) {
        throw new Error(data.error || "Failed to start image compression.");
      }

      state.jobId = data.job_id;
      pollImageProgress(state.jobId);
    } catch (err) {
      state.isCompressing = false;
      showImageView("setup");
      validateForm();
      showToast(err.message || "Image compression failed.", "error");
    }
  }

  function pollImageProgress(jobId) {
    stopPolling();

    const tick = async () => {
      try {
        const resp = await fetch(`/api/image/progress/${encodeURIComponent(jobId)}`);
        const data = await resp.json().catch(() => ({}));

        if (!resp.ok || !data.success) {
          throw new Error(data.error || "Unable to fetch compression progress.");
        }

        updateProgressUI(data);

        if (data.status === "completed") {
          stopPolling();
          state.isCompressing = false;
          renderResults(data);
          return;
        }

        if (data.status === "failed") {
          stopPolling();
          state.isCompressing = false;
          showImageView("setup");
          validateForm();
          showToast(data.error || "Image compression failed.", "error");
          return;
        }

        state.pollTimer = window.setTimeout(tick, POLL_INTERVAL_MS);
      } catch (err) {
        stopPolling();
        state.isCompressing = false;
        showImageView("setup");
        validateForm();
        showToast(err.message || "Lost connection while compressing images.", "error");
      }
    };

    tick();
  }

  function stopPolling() {
    if (state.pollTimer) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function updateProgressUI(data) {
    const pct = Math.max(0, Math.min(100, Number(data.progress || 0)));
    el.progressStatus.textContent = data.message || "Compressing images...";
    el.progressPercent.textContent = `${pct}%`;
    el.progressBarFill.style.width = `${pct}%`;
    el.progressBarTrack.setAttribute("aria-valuenow", String(pct));
    el.progressCount.textContent = `${data.processed_count || 0} of ${
      data.total_count || 0
    } processed`;
    el.progressCurrent.textContent = data.current_file
      ? `Current: ${data.current_file}`
      : "Finalizing...";

    if (Array.isArray(data.items)) {
      el.progressList.innerHTML = "";
      data.items.forEach((item) => {
        const row = document.createElement("div");
        row.className = "img-progress-item";

        const name = document.createElement("span");
        name.className = "truncate";
        name.style.maxWidth = "70%";
        name.textContent = item.original_filename;
        name.title = item.original_filename;

        const badge = document.createElement("span");
        badge.className = `status-pill status-${item.status || "queued"}`;
        badge.textContent =
          item.status === "completed"
            ? "Done"
            : item.status === "processing"
            ? "Compressing..."
            : item.status === "failed"
            ? "Failed"
            : "Queued";

        row.appendChild(name);
        row.appendChild(badge);
        el.progressList.appendChild(row);
      });
    }
  }

  // =========================================================================
  // Results Rendering
  // =========================================================================
  function renderResults(jobData) {
    showImageView("result");
    state.resultsByFileId = {};

    const summary = jobData.summary || {};
    const hasFailures = (summary.failed || 0) > 0;

    el.summaryBanner.className = `result-banner ${
      hasFailures ? "result-banner-warning" : "result-banner-success"
    }`;
    el.summaryHeadline.textContent = jobData.message || "Compression Complete!";
    el.summaryNote.textContent = `Mode: ${summary.mode_label || "Balanced"} \u2022 ${
      summary.succeeded || 0
    } of ${summary.total_files || 0} image${
      (summary.total_files || 0) === 1 ? "" : "s"
    } ready to preview and download.`;

    el.totalOrig.textContent = summary.total_original_formatted || "0 B";
    el.totalComp.textContent = summary.total_compressed_formatted || "0 B";
    const totalRed = Number(summary.total_reduction_percent || 0);
    el.totalSaved.textContent = `${totalRed.toFixed(2)}% (${
      summary.total_saved_formatted || "0 B"
    })`;

    el.downloadAllBtn.href = jobData.download_all_url;
    el.downloadAllBtn.classList.toggle("hidden", (summary.succeeded || 0) < 1);

    el.resultsList.innerHTML = "";
    (jobData.items || []).forEach((item) => {
      if (item.status === "completed" && item.result) {
        state.resultsByFileId[item.file_id] = item.result;
        el.resultsList.appendChild(buildResultCard(item.result));
      } else {
        el.resultsList.appendChild(buildErrorCard(item));
      }
    });
  }

  function buildErrorCard(item) {
    const card = document.createElement("div");
    card.className = "card img-result-card";
    const note = document.createElement("p");
    note.className = "img-result-note note-warning";
    note.textContent = `${item.original_filename}: ${
      item.error || "Compression failed."
    }`;
    card.appendChild(note);
    return card;
  }

  function buildResultCard(res) {
    const card = document.createElement("article");
    card.className = "card img-result-card";

    // Top section: Thumbnail + Filename + Badges + Actions
    const top = document.createElement("div");
    top.className = "img-result-top";

    const identity = document.createElement("div");
    identity.className = "img-result-identity";

    const thumb = document.createElement("div");
    thumb.className = "img-result-thumb checkerboard";
    thumb.title = "Click to open Before / After comparison";
    thumb.addEventListener("click", () => openCompareModal(res.file_id));
    const img = document.createElement("img");
    img.src = res.compressed_preview_url;
    img.alt = res.compressed_filename;
    thumb.appendChild(img);

    const meta = document.createElement("div");
    meta.className = "file-meta";

    const title = document.createElement("p");
    title.className = "file-name";
    title.textContent = res.compressed_filename;
    title.title = res.compressed_filename;

    const badges = document.createElement("div");
    badges.className = "img-badges-row";

    const qBadge = document.createElement("span");
    qBadge.className = `quality-badge ${
      res.quality_indicator === "Excellent Quality"
        ? "badge-excellent"
        : "badge-high"
    }`;
    qBadge.textContent = res.quality_indicator;
    badges.appendChild(qBadge);

    if (res.target_achieved === true) {
      const tBadge = document.createElement("span");
      tBadge.className = "quality-badge badge-excellent";
      tBadge.textContent = "Target Achieved";
      badges.appendChild(tBadge);
    } else if (res.target_achieved === false) {
      const tBadge = document.createElement("span");
      tBadge.className = "quality-badge badge-warn";
      tBadge.textContent = "Target Not Achieved";
      badges.appendChild(tBadge);
    }

    const redBadge = document.createElement("span");
    redBadge.className = "reduction-badge";
    redBadge.textContent =
      res.reduction_percent >= 0
        ? `${res.reduction_percent.toFixed(2)}% smaller`
        : `${Math.abs(res.reduction_percent).toFixed(2)}% larger`;
    badges.appendChild(redBadge);

    meta.appendChild(title);
    meta.appendChild(badges);
    identity.appendChild(thumb);
    identity.appendChild(meta);

    const actions = document.createElement("div");
    actions.className = "img-result-actions";

    const cmpBtn = document.createElement("button");
    cmpBtn.type = "button";
    cmpBtn.className = "btn btn-secondary btn-sm";
    cmpBtn.textContent = "Compare Before / After";
    cmpBtn.addEventListener("click", () => openCompareModal(res.file_id));

    const dlBtn = document.createElement("a");
    dlBtn.href = res.download_url;
    dlBtn.className = "btn btn-primary btn-sm";
    dlBtn.setAttribute("download", res.compressed_filename);
    dlBtn.textContent = "Download";

    actions.appendChild(cmpBtn);
    actions.appendChild(dlBtn);

    top.appendChild(identity);
    top.appendChild(actions);

    // Metrics Grid
    const grid = document.createElement("div");
    grid.className = "img-metrics-grid";

    const psnrText =
      res.is_lossless || res.kept_original
        ? "Lossless"
        : res.psnr !== null && res.psnr !== undefined
        ? `${res.psnr} dB`
        : "N/A";
    const ssimText =
      res.ssim !== null && res.ssim !== undefined
        ? res.ssim.toFixed(4)
        : "N/A";

    const metrics = [
      ["Original Size", res.original_size_formatted],
      ["Compressed Size", res.compressed_size_formatted],
      ["Size Reduction", `${res.reduction_percent.toFixed(2)}%`],
      ["Compression Mode", res.mode_label],
      ["Original Resolution", res.original_resolution],
      ["Compressed Resolution", res.compressed_resolution],
      ["Format", `${res.original_format} \u2192 ${res.output_format}`],
      ["Quality Metrics", `PSNR: ${psnrText} \u2022 SSIM: ${ssimText}`],
    ];

    metrics.forEach(([label, value]) => {
      const cell = document.createElement("div");
      cell.className = "metric-cell";
      const sp = document.createElement("span");
      sp.textContent = label;
      const st = document.createElement("strong");
      st.textContent = value;
      cell.appendChild(sp);
      cell.appendChild(st);
      grid.appendChild(cell);
    });

    card.appendChild(top);
    card.appendChild(grid);

    if (res.status_note) {
      const note = document.createElement("p");
      note.className = `img-result-note ${res.warning ? "note-warning" : ""}`;
      note.textContent = res.status_note;
      card.appendChild(note);
    }

    return card;
  }

  async function resetImageWorkspace() {
    stopPolling();
    const ids = state.files.map((f) => f.file_id);
    await sendImageReset(ids, state.jobId);
    state.files = [];
    state.jobId = null;
    state.isCompressing = false;
    state.resultsByFileId = {};
    renderFileQueue();
    showImageView("setup");
    validateForm();
  }

  // =========================================================================
  // Interactive Image Comparison Modal (Slider, Side-by-Side, Toggle, Zoom)
  // =========================================================================
  function openCompareModal(fileId) {
    const item = state.resultsByFileId[fileId];
    if (!item) return;

    state.cmpItem = item;
    state.cmpView = "slider";
    state.cmpZoom = "fit";
    state.cmpToggleShowOriginal = false;
    state.cmpNaturalWidth = item.compressed_width || item.original_width || 800;
    state.cmpNaturalHeight = item.compressed_height || item.original_height || 600;

    el.compareModalTitle.textContent = item.original_filename;
    el.compareModalMeta.textContent = `${item.mode_label} \u2022 ${item.quality_indicator} \u2022 Saved ${item.reduction_percent.toFixed(
      2
    )}%`;

    el.cmpOrigStats.textContent = `${item.original_size_formatted} \u2022 ${item.original_resolution} \u2022 ${item.original_format}`;
    el.cmpCompStats.textContent = `${item.compressed_size_formatted} \u2022 ${item.compressed_resolution} \u2022 ${item.output_format} (${item.reduction_percent.toFixed(
      2
    )}% smaller)`;

    // Load images
    el.cmpSliderOrigImg.src = item.original_preview_url;
    el.cmpSliderCompImg.src = item.compressed_preview_url;
    el.cmpSideOrigImg.src = item.original_preview_url;
    el.cmpSideCompImg.src = item.compressed_preview_url;
    el.cmpToggleImg.src = item.compressed_preview_url;

    el.cmpSliderRange.value = "50";
    updateSliderPosition(50);
    setCompareView("slider");
    setCompareZoom("fit");

    el.compareModal.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  }

  function closeCompareModal() {
    el.compareModal.classList.add("hidden");
    document.body.style.overflow = "";
    state.cmpItem = null;
  }

  function updateSliderPosition(pct) {
    const clamped = Math.max(0, Math.min(100, Number(pct)));
    el.cmpSliderOverlay.style.clipPath = `inset(0 ${100 - clamped}% 0 0)`;
    el.cmpSliderHandle.style.left = `${clamped}%`;
  }

  function setCompareView(view) {
    state.cmpView = view;
    el.compareModeBtns.forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === view);
    });

    el.compareSliderStage.classList.toggle("hidden", view !== "slider");
    el.compareSideStage.classList.toggle("hidden", view !== "side");
    el.compareToggleStage.classList.toggle("hidden", view !== "toggle");
    el.compareToggleBar.classList.toggle("hidden", view !== "toggle");

    if (view === "toggle") {
      renderToggleImage();
    }
    applyCompareZoom();
  }

  function renderToggleImage() {
    if (!state.cmpItem) return;
    const showOrig = state.cmpToggleShowOriginal;
    el.cmpToggleImg.src = showOrig
      ? state.cmpItem.original_preview_url
      : state.cmpItem.compressed_preview_url;
    el.cmpToggleBadge.textContent = showOrig ? "Original" : "Compressed";
    el.cmpShowOrigBtn.className = showOrig
      ? "btn btn-primary btn-sm"
      : "btn btn-secondary btn-sm";
    el.cmpShowCompBtn.className = !showOrig
      ? "btn btn-primary btn-sm"
      : "btn btn-secondary btn-sm";
  }

  function setCompareZoom(zoom) {
    state.cmpZoom = zoom;
    el.zoomPresetBtns.forEach((btn) => {
      const target = btn.dataset.zoom;
      btn.classList.toggle("active", String(zoom) === target);
    });
    el.zoomLabel.textContent = zoom === "fit" ? "Fit" : `${zoom}%`;
    applyCompareZoom();
  }

  function applyCompareZoom() {
    const natW = state.cmpNaturalWidth || 800;
    const natH = state.cmpNaturalHeight || 600;
    const imgs = [
      el.cmpSliderCompImg,
      el.cmpSliderOrigImg,
      el.cmpSideOrigImg,
      el.cmpSideCompImg,
      el.cmpToggleImg,
    ];

    if (state.cmpZoom === "fit") {
      const maxH = Math.max(260, Math.floor(window.innerHeight * 0.52));
      const maxW =
        state.cmpView === "side"
          ? Math.max(240, Math.floor(el.compareViewport.clientWidth * 0.45))
          : Math.max(300, el.compareViewport.clientWidth - 40);
      const scale = Math.min(1, maxW / natW, maxH / natH);
      const w = Math.max(1, Math.round(natW * scale));
      const h = Math.max(1, Math.round(natH * scale));
      imgs.forEach((img) => {
        img.style.width = `${w}px`;
        img.style.height = `${h}px`;
      });
    } else {
      const factor = Number(state.cmpZoom) / 100;
      const w = Math.max(1, Math.round(natW * factor));
      const h = Math.max(1, Math.round(natH * factor));
      imgs.forEach((img) => {
        img.style.width = `${w}px`;
        img.style.height = `${h}px`;
      });
    }
  }

  function stepZoom(direction) {
    const steps = [25, 50, 75, 100, 150, 200, 300];
    let current = state.cmpZoom === "fit" ? 100 : Number(state.cmpZoom);
    if (direction > 0) {
      const next = steps.find((s) => s > current) || 300;
      setCompareZoom(next);
    } else {
      const prev = [...steps].reverse().find((s) => s < current) || 25;
      setCompareZoom(prev);
    }
  }

  // Synchronized scroll in Side-by-Side view
  let isSyncingScroll = false;
  function syncScroll(source, target) {
    if (isSyncingScroll) return;
    isSyncingScroll = true;
    target.scrollLeft = source.scrollLeft;
    target.scrollTop = source.scrollTop;
    window.requestAnimationFrame(() => {
      isSyncingScroll = false;
    });
  }

  el.cmpSideOrigScroll.addEventListener("scroll", () =>
    syncScroll(el.cmpSideOrigScroll, el.cmpSideCompScroll)
  );
  el.cmpSideCompScroll.addEventListener("scroll", () =>
    syncScroll(el.cmpSideCompScroll, el.cmpSideOrigScroll)
  );

  // =========================================================================
  // Event Bindings
  // =========================================================================
  el.dropZone.addEventListener("click", () => {
    if (!state.isUploading && !state.isCompressing) el.fileInput.click();
  });

  el.dropZone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (!state.isUploading && !state.isCompressing) el.fileInput.click();
    }
  });

  ["dragenter", "dragover"].forEach((evt) => {
    el.dropZone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      el.dropZone.classList.add("drag-over");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    el.dropZone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      el.dropZone.classList.remove("drag-over");
    });
  });

  el.dropZone.addEventListener("drop", (e) => {
    const files = e.dataTransfer && e.dataTransfer.files;
    if (files && files.length > 0) handleImageFiles(files);
  });

  el.fileInput.addEventListener("change", () => {
    if (el.fileInput.files && el.fileInput.files.length > 0) {
      handleImageFiles(el.fileInput.files);
    }
  });

  el.addMoreBtn.addEventListener("click", () => {
    if (!state.isUploading && !state.isCompressing) el.fileInput.click();
  });

  el.clearAllBtn.addEventListener("click", clearAllFiles);

  el.modeCards.forEach((card) => {
    card.addEventListener("click", () => {
      state.mode = card.dataset.mode;
      el.modeCards.forEach((c) => {
        const active = c.dataset.mode === state.mode;
        c.classList.toggle("active", active);
        c.setAttribute("aria-checked", String(active));
      });
    });
  });

  el.formatBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.outputFormat = btn.dataset.format;
      el.formatBtns.forEach((b) => {
        const active = b.dataset.format === state.outputFormat;
        b.classList.toggle("active", active);
        b.setAttribute("aria-pressed", String(active));
      });
      updateConditionalSettings();
    });
  });

  el.enableTargetCheck.addEventListener("change", () => {
    el.targetFields.classList.toggle("hidden", !el.enableTargetCheck.checked);
    validateForm();
  });

  el.unitBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.targetUnit = btn.dataset.unit;
      el.unitBtns.forEach((b) => {
        const active = b.dataset.unit === state.targetUnit;
        b.classList.toggle("active", active);
        b.setAttribute("aria-pressed", String(active));
      });
      updatePresetHighlight();
      validateForm();
    });
  });

  el.presetChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      el.targetSizeInput.value = chip.dataset.value;
      state.targetUnit = chip.dataset.unit;
      el.unitBtns.forEach((b) => {
        const active = b.dataset.unit === state.targetUnit;
        b.classList.toggle("active", active);
        b.setAttribute("aria-pressed", String(active));
      });
      updatePresetHighlight();
      validateForm();
    });
  });

  el.targetSizeInput.addEventListener("input", () => {
    updatePresetHighlight();
    validateForm();
  });

  el.enableResizeCheck.addEventListener("change", () => {
    el.resizeFields.classList.toggle("hidden", !el.enableResizeCheck.checked);
  });

  el.compressBtn.addEventListener("click", startImageCompression);
  el.compressAnotherBtn.addEventListener("click", resetImageWorkspace);

  // Comparison Modal Bindings
  el.compareBackdrop.addEventListener("click", closeCompareModal);
  el.compareCloseBtn.addEventListener("click", closeCompareModal);

  el.compareModeBtns.forEach((btn) => {
    btn.addEventListener("click", () => setCompareView(btn.dataset.view));
  });

  el.cmpSliderRange.addEventListener("input", (e) => {
    updateSliderPosition(e.target.value);
  });

  el.zoomPresetBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const z = btn.dataset.zoom;
      setCompareZoom(z === "fit" ? "fit" : Number(z));
    });
  });

  el.zoomInBtn.addEventListener("click", () => stepZoom(1));
  el.zoomOutBtn.addEventListener("click", () => stepZoom(-1));

  el.cmpShowOrigBtn.addEventListener("click", () => {
    state.cmpToggleShowOriginal = true;
    renderToggleImage();
  });
  el.cmpShowCompBtn.addEventListener("click", () => {
    state.cmpToggleShowOriginal = false;
    renderToggleImage();
  });
  el.compareToggleStage.addEventListener("click", () => {
    state.cmpToggleShowOriginal = !state.cmpToggleShowOriginal;
    renderToggleImage();
  });

  document.addEventListener("keydown", (e) => {
    if (el.compareModal.classList.contains("hidden")) return;
    if (e.key === "Escape") {
      closeCompareModal();
    } else if (e.key === " " && state.cmpView === "toggle") {
      e.preventDefault();
      state.cmpToggleShowOriginal = !state.cmpToggleShowOriginal;
      renderToggleImage();
    }
  });

  window.addEventListener("resize", () => {
    if (!el.compareModal.classList.contains("hidden") && state.cmpZoom === "fit") {
      applyCompareZoom();
    }
  });

  // Initial state
  updateConditionalSettings();
  updatePresetHighlight();
  validateForm();
})();
