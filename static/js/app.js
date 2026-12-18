(() => {
  "use strict";

  const MIN_TARGET_BYTES = 10 * 1024;
  const POLL_INTERVAL_MS = 450;

  const state = {
    file: null,
    targetUnit: "MB",
    jobId: null,
    isUploading: false,
    isCompressing: false,
    pollTimer: null,
    autoDownloadTriggered: false,
  };

  // DOM Elements
  const el = {
    setupView: document.getElementById("setupView"),
    processingView: document.getElementById("processingView"),
    resultView: document.getElementById("resultView"),

    dropZone: document.getElementById("dropZone"),
    fileInput: document.getElementById("fileInput"),
    uploadingState: document.getElementById("uploadingState"),
    fileCard: document.getElementById("fileCard"),
    fileName: document.getElementById("fileName"),
    fileSize: document.getElementById("fileSize"),
    filePages: document.getElementById("filePages"),
    replaceFileBtn: document.getElementById("replaceFileBtn"),
    removeFileBtn: document.getElementById("removeFileBtn"),

    targetSizeInput: document.getElementById("targetSizeInput"),
    targetHint: document.getElementById("targetHint"),
    unitButtons: document.querySelectorAll(".unit-btn"),
    presetChips: document.querySelectorAll(".preset-chip"),
    compressBtn: document.getElementById("compressBtn"),

    progressStatus: document.getElementById("progressStatus"),
    progressDetail: document.getElementById("progressDetail"),
    progressPercent: document.getElementById("progressPercent"),
    progressBarTrack: document.getElementById("progressBarTrack"),
    progressBarFill: document.getElementById("progressBarFill"),
    progressAttempt: document.getElementById("progressAttempt"),
    progressTargetLabel: document.getElementById("progressTargetLabel"),

    resultBanner: document.getElementById("resultBanner"),
    resultBannerIcon: document.getElementById("resultBannerIcon"),
    resultHeadline: document.getElementById("resultHeadline"),
    resultNote: document.getElementById("resultNote"),
    reductionBadge: document.getElementById("reductionBadge"),
    compOriginalSize: document.getElementById("compOriginalSize"),
    compFinalSize: document.getElementById("compFinalSize"),
    compFinalBar: document.getElementById("compFinalBar"),
    compTargetMarker: document.getElementById("compTargetMarker"),

    resOriginalName: document.getElementById("resOriginalName"),
    resOriginalSize: document.getElementById("resOriginalSize"),
    resPages: document.getElementById("resPages"),
    resCompressedName: document.getElementById("resCompressedName"),
    resCompressedSize: document.getElementById("resCompressedSize"),
    resTargetSize: document.getElementById("resTargetSize"),
    resReduction: document.getElementById("resReduction"),
    downloadBtn: document.getElementById("downloadBtn"),
    compressAnotherBtn: document.getElementById("compressAnotherBtn"),

    toastContainer: document.getElementById("toastContainer"),
  };

  const maxUploadMB = Number(document.body.dataset.maxUploadMb || "100");

  // Toast Notifications
  function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${type === "error" ? "toast-error" : type === "success" ? "toast-success" : ""}`;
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

  // View State Switching
  function showView(viewName) {
    el.setupView.classList.toggle("hidden", viewName !== "setup");
    el.processingView.classList.toggle("hidden", viewName !== "processing");
    el.resultView.classList.toggle("hidden", viewName !== "result");
  }

  // Target Size Helpers
  function getTargetBytes() {
    const raw = el.targetSizeInput.value.trim();
    if (!raw) return null;
    const val = Number(raw);
    if (!Number.isFinite(val) || val <= 0) return null;
    const mult = state.targetUnit === "KB" ? 1024 : 1024 * 1024;
    return Math.round(val * mult);
  }

  function updatePresetHighlight() {
    const currentVal = Number(el.targetSizeInput.value);
    el.presetChips.forEach((chip) => {
      const chipVal = Number(chip.dataset.value);
      const chipUnit = chip.dataset.unit;
      const match = chipUnit === state.targetUnit && chipVal === currentVal;
      chip.classList.toggle("active", match);
    });
  }

  function validateForm() {
    const targetBytes = getTargetBytes();
    el.targetSizeInput.classList.remove("input-invalid");
    el.targetHint.classList.remove("hint-warning", "hint-error");

    let targetValid = true;
    if (targetBytes === null) {
      targetValid = false;
      el.targetSizeInput.classList.add("input-invalid");
      el.targetHint.classList.add("hint-error");
      el.targetHint.textContent = "Please enter a valid positive number.";
    } else if (targetBytes < MIN_TARGET_BYTES) {
      targetValid = false;
      el.targetSizeInput.classList.add("input-invalid");
      el.targetHint.classList.add("hint-error");
      el.targetHint.textContent = "Minimum target size is 10 KB.";
    } else if (state.file && targetBytes >= state.file.size_bytes) {
      el.targetHint.classList.add("hint-warning");
      el.targetHint.textContent =
        "Target is larger than or equal to the original file size. Original quality will be preserved.";
    } else {
      el.targetHint.textContent =
        "Enter your desired maximum size or choose a quick preset below.";
    }

    el.compressBtn.disabled =
      !state.file || !targetValid || state.isUploading || state.isCompressing;
  }

  // Upload Handling
  async function handleFileSelection(file) {
    if (!file) return;

    if (!file.name.toLowerCase().endsWith(".pdf")) {
      showToast("Please upload a valid PDF file.", "error");
      return;
    }

    if (file.size > maxUploadMB * 1024 * 1024) {
      showToast(
        `File is too large. Maximum allowed size is ${maxUploadMB} MB.`,
        "error"
      );
      return;
    }

    // Clean up previous file if replacing
    if (state.file) {
      await sendReset(state.file.file_id, state.jobId);
      state.file = null;
      state.jobId = null;
    }

    state.isUploading = true;
    el.dropZone.classList.add("hidden");
    el.fileCard.classList.add("hidden");
    el.uploadingState.classList.remove("hidden");
    validateForm();

    const formData = new FormData();
    formData.append("file", file);

    try {
      const resp = await fetch("/api/upload", {
        method: "POST",
        body: formData,
      });
      const data = await resp.json().catch(() => ({}));

      if (!resp.ok || !data.success) {
        throw new Error(data.error || "Please upload a valid PDF file.");
      }

      state.file = data.file;
      renderSelectedFile(data.file);
    } catch (err) {
      showToast(err.message || "Failed to upload PDF.", "error");
      el.dropZone.classList.remove("hidden");
      el.fileCard.classList.add("hidden");
    } finally {
      state.isUploading = false;
      el.uploadingState.classList.add("hidden");
      el.fileInput.value = "";
      validateForm();
    }
  }

  function renderSelectedFile(fileInfo) {
    el.fileName.textContent = fileInfo.filename;
    el.fileName.title = fileInfo.filename;
    el.fileSize.textContent = fileInfo.size_formatted;
    const pageWord = fileInfo.page_count === 1 ? "page" : "pages";
    el.filePages.textContent = `${fileInfo.page_count} ${pageWord}`;

    el.dropZone.classList.add("hidden");
    el.fileCard.classList.remove("hidden");
    validateForm();
  }

  async function removeSelectedFile() {
    if (state.file) {
      await sendReset(state.file.file_id, state.jobId);
    }
    state.file = null;
    state.jobId = null;
    el.fileCard.classList.add("hidden");
    el.dropZone.classList.remove("hidden");
    validateForm();
  }

  // Compression & Polling
  async function startCompression() {
    if (!state.file || state.isCompressing) return;
    const targetBytes = getTargetBytes();
    if (!targetBytes || targetBytes < MIN_TARGET_BYTES) {
      validateForm();
      return;
    }

    state.isCompressing = true;
    state.autoDownloadTriggered = false;
    el.compressBtn.disabled = true;

    const targetValue = Number(el.targetSizeInput.value.trim());

    showView("processing");
    updateProgressUI({
      status: "analyzing",
      progress: 5,
      message: "Analyzing PDF...",
      current_attempt: 0,
      total_attempts: 6,
      current_level: "",
    });
    el.progressTargetLabel.textContent = `Target: ${targetValue} ${state.targetUnit}`;

    try {
      const resp = await fetch("/api/compress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_id: state.file.file_id,
          target_size: targetValue,
          unit: state.targetUnit,
        }),
      });
      const data = await resp.json().catch(() => ({}));

      if (!resp.ok || !data.success) {
        throw new Error(data.error || "Compression failed. Please try another PDF.");
      }

      state.jobId = data.job_id;
      el.progressTargetLabel.textContent = `Target: ${data.target_formatted}`;
      pollProgress(state.jobId);
    } catch (err) {
      state.isCompressing = false;
      showView("setup");
      validateForm();
      showToast(err.message || "Compression failed.", "error");
    }
  }

  function pollProgress(jobId) {
    stopPolling();

    const tick = async () => {
      try {
        const resp = await fetch(`/api/progress/${encodeURIComponent(jobId)}`);
        const data = await resp.json().catch(() => ({}));

        if (!resp.ok || !data.success) {
          throw new Error(data.error || "Unable to read compression progress.");
        }

        updateProgressUI(data);

        if (data.status === "completed" && data.result) {
          stopPolling();
          state.isCompressing = false;
          renderResult(data.result);
          triggerAutoDownload(data.result.download_url, data.result.compressed_filename);
          return;
        }

        if (data.status === "failed") {
          stopPolling();
          state.isCompressing = false;
          showView("setup");
          validateForm();
          showToast(data.error || "Compression failed. Please try another PDF.", "error");
          return;
        }

        state.pollTimer = window.setTimeout(tick, POLL_INTERVAL_MS);
      } catch (err) {
        stopPolling();
        state.isCompressing = false;
        showView("setup");
        validateForm();
        showToast(err.message || "Connection lost while compressing.", "error");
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
    el.progressStatus.textContent = data.message || "Compressing PDF...";
    el.progressPercent.textContent = `${pct}%`;
    el.progressBarFill.style.width = `${pct}%`;
    el.progressBarTrack.setAttribute("aria-valuenow", String(pct));

    if (data.current_attempt > 0) {
      const levelPart = data.current_level ? ` \u2022 ${data.current_level}` : "";
      el.progressAttempt.textContent = `Attempt ${data.current_attempt} of ${data.total_attempts}${levelPart}`;
      el.progressDetail.textContent =
        "Testing compression profile against original PDF to preserve quality";
    } else if (data.status === "evaluating") {
      el.progressAttempt.textContent = "Validating output PDF integrity...";
      el.progressDetail.textContent = "Selecting highest-quality candidate within target";
    } else {
      el.progressAttempt.textContent = "Inspecting document structure...";
      el.progressDetail.textContent = "Preparing adaptive compression engine";
    }
  }

  // Result Rendering & Auto Download
  function renderResult(res) {
    showView("result");

    const achieved = Boolean(res.target_achieved);
    el.resultBanner.className = `result-banner ${
      achieved ? "result-banner-success" : "result-banner-warning"
    }`;

    if (achieved) {
      el.resultBannerIcon.innerHTML =
        '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>';
      el.resultHeadline.textContent = "Target Successfully Achieved!";
    } else {
      el.resultBannerIcon.innerHTML =
        '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line></svg>';
      el.resultHeadline.textContent = "Smallest Valid Size Created";
    }
    el.resultNote.textContent = res.status_note;

    // Comparison bars
    const origBytes = Math.max(1, res.original_size_bytes);
    const compressedPct = Math.min(
      100,
      Math.max(4, (res.compressed_size_bytes / origBytes) * 100)
    );
    el.compOriginalSize.textContent = res.original_size_formatted;
    el.compFinalSize.textContent = res.compressed_size_formatted;
    el.reductionBadge.textContent = `${res.reduction_percent.toFixed(2)}% smaller`;
    el.compFinalBar.style.width = `${compressedPct.toFixed(1)}%`;
    el.compFinalBar.classList.toggle("bar-warning", !achieved);

    const targetPct = (res.target_size_bytes / origBytes) * 100;
    if (targetPct > 2 && targetPct < 98) {
      el.compTargetMarker.style.left = `${targetPct.toFixed(1)}%`;
      el.compTargetMarker.title = `Target: ${res.target_size_formatted}`;
      el.compTargetMarker.classList.remove("hidden");
    } else {
      el.compTargetMarker.classList.add("hidden");
    }

    // Metadata
    el.resOriginalName.textContent = res.original_filename;
    el.resOriginalName.title = res.original_filename;
    el.resOriginalSize.textContent = res.original_size_formatted;
    el.resPages.textContent = String(res.page_count);

    el.resCompressedName.textContent = res.compressed_filename;
    el.resCompressedName.title = res.compressed_filename;
    el.resCompressedSize.textContent = res.compressed_size_formatted;
    el.resTargetSize.textContent = res.target_size_formatted;
    el.resReduction.textContent = `${res.reduction_percent.toFixed(2)}%`;

    el.downloadBtn.href = res.download_url;
    el.downloadBtn.setAttribute("download", res.compressed_filename);
  }

  function triggerAutoDownload(url, filename) {
    if (state.autoDownloadTriggered) return;
    state.autoDownloadTriggered = true;

    const link = document.createElement("a");
    link.href = url;
    link.download = filename || "document_compressed.pdf";
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    window.setTimeout(() => link.remove(), 1000);
  }

  async function sendReset(fileId, jobId) {
    if (!fileId && !jobId) return;
    try {
      await fetch("/api/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_id: fileId, job_id: jobId }),
      });
    } catch {
      // Best-effort cleanup
    }
  }

  async function resetWorkspace() {
    stopPolling();
    await sendReset(state.file ? state.file.file_id : null, state.jobId);
    state.file = null;
    state.jobId = null;
    state.isCompressing = false;
    state.autoDownloadTriggered = false;

    el.fileCard.classList.add("hidden");
    el.dropZone.classList.remove("hidden");
    showView("setup");
    validateForm();
  }

  // Event Bindings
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
    if (files && files.length > 0) {
      handleFileSelection(files[0]);
    }
  });

  el.fileInput.addEventListener("change", () => {
    if (el.fileInput.files && el.fileInput.files.length > 0) {
      handleFileSelection(el.fileInput.files[0]);
    }
  });

  el.replaceFileBtn.addEventListener("click", () => {
    if (!state.isUploading && !state.isCompressing) el.fileInput.click();
  });

  el.removeFileBtn.addEventListener("click", removeSelectedFile);

  el.unitButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.targetUnit = btn.dataset.unit;
      el.unitButtons.forEach((b) => {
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
      const val = chip.dataset.value;
      const unit = chip.dataset.unit;
      el.targetSizeInput.value = val;
      state.targetUnit = unit;
      el.unitButtons.forEach((b) => {
        const active = b.dataset.unit === unit;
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

  el.compressBtn.addEventListener("click", startCompression);
  el.compressAnotherBtn.addEventListener("click", resetWorkspace);

  // Initial state
  updatePresetHighlight();
  validateForm();
})();
