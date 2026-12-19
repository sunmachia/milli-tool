const MAX_FILES = 50;
const MAX_OUTPUT_PIXELS = 100_000_000;
const SUPPORTED_EXT = /\.(jpe?g|png|webp)$/i;

const els = {
  fileInput: document.getElementById('file-input'),
  dropzone: document.getElementById('dropzone'),
  fileStatus: document.getElementById('file-status'),
  format: document.getElementById('format'),
  qualitySetting: document.getElementById('quality-setting'),
  quality: document.getElementById('quality'),
  qualityValue: document.getElementById('quality-value'),
  qualityDesc: document.getElementById('quality-desc'),
  resizeMode: document.getElementById('resize-mode'),
  resizePxWrap: document.getElementById('resize-px-wrap'),
  resizePxLabel: document.getElementById('resize-px-label'),
  resizePx: document.getElementById('resize-px'),
  resizePercentWrap: document.getElementById('resize-percent-wrap'),
  resizePercent: document.getElementById('resize-percent'),
  noUpscaleWrap: document.getElementById('no-upscale-wrap'),
  noUpscale: document.getElementById('no-upscale'),
  summaryText: document.getElementById('summary-text'),
  clearAll: document.getElementById('clear-all'),
  downloadAll: document.getElementById('download-all'),
  emptyState: document.getElementById('empty-state'),
  resultList: document.getElementById('result-list'),
};

const EXT_BY_TYPE = {
  'image/webp': 'webp',
  'image/jpeg': 'jpg',
  'image/png': 'png',
};

let items = [];
let nextId = 1;
let runId = 0;
let debounceTimer = null;
let downloadingAll = false;

/* ---------- UI helpers ---------- */

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
  const mb = kb / 1024;
  return `${mb.toFixed(mb < 10 ? 2 : 1)} MB`;
}

function getSizeDiff(originalSize, outputSize) {
  if (!originalSize) return { text: '同じサイズ', className: 'is-same' };
  if (outputSize < originalSize) {
    const pct = Math.round((1 - outputSize / originalSize) * 100);
    if (pct <= 0) return { text: 'ほぼ同じ', className: 'is-same' };
    return { text: `${pct}%削減`, className: 'is-smaller' };
  }
  if (outputSize > originalSize) {
    const pct = Math.round((outputSize / originalSize - 1) * 100);
    if (pct <= 0) return { text: 'ほぼ同じ', className: 'is-same' };
    return { text: `${pct}%増`, className: 'is-larger' };
  }
  return { text: '同じサイズ', className: 'is-same' };
}

function setFileStatus(text) {
  els.fileStatus.textContent = text || '';
  els.fileStatus.classList.toggle('hidden', !text);
}

function updateQualityUI() {
  const isPng = els.format.value === 'image/png';
  els.quality.disabled = isPng;
  els.qualitySetting.classList.toggle('is-disabled', isPng);
  if (isPng) {
    els.qualityValue.textContent = '対象外';
    els.qualityDesc.textContent = 'PNGは可逆圧縮のため、画質スライダーは適用されません。';
  } else {
    els.qualityValue.textContent = `${els.quality.value}%`;
    els.qualityDesc.textContent = '80%前後がサイズと画質のバランスに良い目安です。';
  }
}

function updateResizeUI() {
  const mode = els.resizeMode.value;
  const showPx = mode === 'longest' || mode === 'width' || mode === 'height';
  els.resizePxWrap.classList.toggle('hidden', !showPx);
  els.resizePercentWrap.classList.toggle('hidden', mode !== 'percent');
  els.noUpscaleWrap.classList.toggle('hidden', mode === 'none' || mode === 'percent');
  const labels = { longest: '長辺 (px)', width: '幅 (px)', height: '高さ (px)' };
  if (labels[mode]) els.resizePxLabel.textContent = labels[mode];
}

function getValidationMessage(settings) {
  if (settings.error === 'px') return 'サイズは 16〜12000 の整数で入力してください。';
  if (settings.error === 'percent') return '縮小率は 1〜100 の整数で入力してください。';
  return '';
}

function applyValidationUI(settings) {
  const pxInvalid = settings.error === 'px';
  const percentInvalid = settings.error === 'percent';
  if (pxInvalid) els.resizePx.setAttribute('aria-invalid', 'true');
  else els.resizePx.removeAttribute('aria-invalid');
  if (percentInvalid) els.resizePercent.setAttribute('aria-invalid', 'true');
  else els.resizePercent.removeAttribute('aria-invalid');
}

/* ---------- Settings ---------- */

function parseIntegerInput(raw, min, max) {
  const trimmed = String(raw).trim();
  if (!trimmed) return null;
  const n = Number(trimmed);
  if (!Number.isFinite(n)) return null;
  const rounded = Math.round(n);
  if (rounded < min || rounded > max) return null;
  return rounded;
}

function readSettings() {
  const type = els.format.value;
  const qualityRaw = Number(els.quality.value);
  const quality = Math.min(100, Math.max(40, Number.isFinite(qualityRaw) ? qualityRaw : 80)) / 100;
  const mode = els.resizeMode.value;
  const noUpscale = els.noUpscale.checked;
  let px = null;
  let percent = null;

  if (mode === 'longest' || mode === 'width' || mode === 'height') {
    px = parseIntegerInput(els.resizePx.value, 16, 12000);
    if (px === null) return { error: 'px' };
  } else if (mode === 'percent') {
    percent = parseIntegerInput(els.resizePercent.value, 1, 100);
    if (percent === null) return { error: 'percent' };
  }

  return { type, quality, mode, noUpscale, px, percent, error: null };
}

/* ---------- Item creation ---------- */

function isSupportedImage(file) {
  if (!file) return false;
  if (['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) return true;
  return !file.type && SUPPORTED_EXT.test(file.name);
}

function buildRow(item) {
  const row = document.createElement('li');
  row.className = 'result-item';

  const thumb = document.createElement('div');
  thumb.className = 'result-thumb is-loading';
  thumb.setAttribute('aria-hidden', 'true');

  const info = document.createElement('div');
  info.className = 'result-info';

  const name = document.createElement('p');
  name.className = 'result-name';
  name.textContent = item.file.name;
  name.title = item.file.name;

  const specs = document.createElement('div');
  specs.className = 'result-specs';

  const originalSpec = document.createElement('span');
  originalSpec.className = 'spec-original';
  originalSpec.textContent = formatBytes(item.file.size);

  const arrow = document.createElement('span');
  arrow.className = 'spec-arrow hidden';
  arrow.setAttribute('aria-hidden', 'true');
  arrow.textContent = '→';

  const outputSpec = document.createElement('span');
  outputSpec.className = 'spec-output hidden';

  const badge = document.createElement('span');
  badge.className = 'size-badge hidden';

  specs.append(originalSpec, arrow, outputSpec, badge);
  info.append(name, specs);

  const status = document.createElement('p');
  status.className = 'result-status';
  status.textContent = '読み込み中…';
  info.appendChild(status);

  const actions = document.createElement('div');
  actions.className = 'result-actions';

  const saveBtn = document.createElement('button');
  saveBtn.type = 'button';
  saveBtn.className = 'btn btn-primary btn-sm';
  saveBtn.textContent = '保存';
  saveBtn.disabled = true;
  saveBtn.addEventListener('click', () => downloadItem(item));

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn btn-ghost btn-sm';
  removeBtn.textContent = '削除';
  removeBtn.setAttribute('aria-label', `${item.file.name} を削除`);
  removeBtn.addEventListener('click', () => removeItem(item));

  actions.append(saveBtn, removeBtn);
  row.append(thumb, info, actions);

  return { row, thumb, name, originalSpec, arrow, outputSpec, badge, status, saveBtn, removeBtn };
}

function createItem(file, key) {
  const item = {
    id: nextId++,
    key,
    file,
    sourceUrl: null,
    img: null,
    loadPromise: null,
    loadError: null,
    width: 0,
    height: 0,
    status: 'loading',
    result: null,
    removed: false,
    ui: null,
  };
  item.ui = buildRow(item);
  items.push(item);
  els.resultList.appendChild(item.ui.row);
  return item;
}

function addFiles(fileList) {
  const incoming = Array.from(fileList || []);
  if (!incoming.length) return;

  let added = 0;
  let skippedUnsupported = 0;
  let skippedDuplicate = 0;
  let skippedLimit = 0;

  for (const file of incoming) {
    if (!isSupportedImage(file)) {
      skippedUnsupported++;
      continue;
    }
    if (items.length >= MAX_FILES) {
      skippedLimit++;
      continue;
    }
    const key = `${file.name}:${file.size}:${file.lastModified}`;
    if (items.some((it) => it.key === key)) {
      skippedDuplicate++;
      continue;
    }
    createItem(file, key);
    added++;
  }

  const messages = [];
  if (skippedUnsupported) messages.push(`JPG / PNG / WebP 以外のファイルを ${skippedUnsupported} 件スキップしました。`);
  if (skippedDuplicate) messages.push(`追加済みと同じ画像を ${skippedDuplicate} 件スキップしました。`);
  if (skippedLimit) messages.push(`一度に追加できるのは最大 ${MAX_FILES} 枚までのため、${skippedLimit} 件をスキップしました。`);
  setFileStatus(messages.join(' '));

  if (added > 0) {
    processAll();
  }
}

function removeItem(item) {
  if (item.removed) return;
  item.removed = true;
  cleanupItem(item);

  const index = items.indexOf(item);
  if (index >= 0) items.splice(index, 1);
  item.ui.row.remove();

  if (!items.length) {
    runId++;
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  refreshSummary();
}

function cleanupItem(item) {
  if (item.result) {
    URL.revokeObjectURL(item.result.url);
    item.result = null;
  }
  if (item.sourceUrl) {
    URL.revokeObjectURL(item.sourceUrl);
    item.sourceUrl = null;
  }
  item.img = null;
}

function clearAllItems() {
  runId++;
  clearTimeout(debounceTimer);
  debounceTimer = null;

  for (const item of items) {
    item.removed = true;
    cleanupItem(item);
  }
  items = [];
  els.resultList.replaceChildren();
  setFileStatus('');
  refreshSummary();
}

/* ---------- Summary / state rendering ---------- */

function updateEmptyState() {
  const hasItems = items.length > 0;
  els.emptyState.classList.toggle('hidden', hasItems);
  els.resultList.classList.toggle('hidden', !hasItems);
}

function refreshSummary() {
  updateEmptyState();

  if (!items.length) {
    els.summaryText.textContent = 'まだ画像が選ばれていません';
    els.clearAll.classList.add('hidden');
    els.downloadAll.classList.add('hidden');
    return;
  }

  const readyItems = items.filter((it) => it.status === 'ready' && it.result);
  const errorCount = items.filter((it) => it.status === 'error').length;
  const busyCount = items.filter((it) => it.status === 'loading' || it.status === 'processing').length;

  els.clearAll.classList.remove('hidden');

  if (busyCount > 0) {
    els.downloadAll.classList.add('hidden');
    els.summaryText.textContent = `変換中…（${readyItems.length}/${items.length} 枚完了）`;
    return;
  }

  if (!readyItems.length) {
    els.downloadAll.classList.add('hidden');
    els.summaryText.textContent = errorCount > 0
      ? `${errorCount} 枚を変換できませんでした`
      : 'まだ画像が選ばれていません';
    return;
  }

  const totalIn = readyItems.reduce((sum, it) => sum + it.file.size, 0);
  const totalOut = readyItems.reduce((sum, it) => sum + it.result.size, 0);
  let text = `${readyItems.length} 枚 ・ ${formatBytes(totalIn)} → ${formatBytes(totalOut)}`;
  if (totalOut < totalIn) {
    const pct = Math.round((1 - totalOut / totalIn) * 100);
    if (pct > 0) text += `（${pct}%削減）`;
  } else if (totalOut > totalIn) {
    const pct = Math.round((totalOut / totalIn - 1) * 100);
    if (pct > 0) text += `（${pct}%増）`;
  }
  if (errorCount > 0) text += ` ・ ${errorCount} 枚エラー`;
  els.summaryText.textContent = text;

  els.downloadAll.classList.remove('hidden');
  els.downloadAll.disabled = downloadingAll;
}

function markItemBusy(item) {
  const ui = item.ui;
  item.status = item.img ? 'processing' : 'loading';
  ui.status.textContent = item.img ? '変換中…' : '読み込み中…';
  ui.status.classList.remove('hidden', 'is-error');
  ui.saveBtn.disabled = true;
  ui.thumb.classList.remove('is-error');
  ui.thumb.classList.toggle('is-loading', !item.result);
  if (item.width && item.height) {
    ui.originalSpec.textContent = `${item.width} × ${item.height} ・ ${formatBytes(item.file.size)}`;
  }
}

function applyResult(item, result) {
  if (item.result) URL.revokeObjectURL(item.result.url);
  item.result = result;
  item.status = 'ready';

  const ui = item.ui;
  ui.thumb.classList.remove('is-loading', 'is-error');
  const img = document.createElement('img');
  img.alt = '';
  img.src = result.url;
  ui.thumb.replaceChildren(img);

  ui.originalSpec.textContent = `${item.width} × ${item.height} ・ ${formatBytes(item.file.size)}`;
  ui.arrow.classList.remove('hidden');
  ui.outputSpec.classList.remove('hidden');
  ui.outputSpec.textContent = `${result.width} × ${result.height} ・ ${formatBytes(result.size)}`;

  const diff = getSizeDiff(item.file.size, result.size);
  ui.badge.classList.remove('hidden', 'is-smaller', 'is-larger', 'is-same');
  ui.badge.textContent = diff.text;
  ui.badge.classList.add(diff.className);

  ui.status.textContent = '';
  ui.status.classList.add('hidden');
  ui.status.classList.remove('is-error');

  ui.saveBtn.disabled = false;
  ui.saveBtn.setAttribute('aria-label', `${getOutputName(item)} を保存`);
}

function setItemError(item, message) {
  if (item.result) {
    URL.revokeObjectURL(item.result.url);
    item.result = null;
  }
  item.status = 'error';

  const ui = item.ui;
  ui.thumb.classList.remove('is-loading');
  ui.thumb.classList.add('is-error');
  ui.thumb.replaceChildren();
  if (item.width && item.height) {
    ui.originalSpec.textContent = `${item.width} × ${item.height} ・ ${formatBytes(item.file.size)}`;
  }
  ui.arrow.classList.add('hidden');
  ui.outputSpec.classList.add('hidden');
  ui.badge.classList.add('hidden');
  ui.status.textContent = message;
  ui.status.classList.remove('hidden');
  ui.status.classList.add('is-error');
  ui.saveBtn.disabled = true;
}

/* ---------- Loading / encoding ---------- */

function ensureLoaded(item) {
  if (item.img) return Promise.resolve();
  if (!item.loadPromise) {
    item.loadPromise = (async () => {
      const url = URL.createObjectURL(item.file);
      try {
        const img = new Image();
        img.decoding = 'async';
        img.src = url;
        if (typeof img.decode === 'function') {
          await img.decode();
        } else {
          await new Promise((resolve, reject) => {
            img.onload = resolve;
            img.onerror = () => reject(new Error('load error'));
          });
        }
        if (!img.naturalWidth || !img.naturalHeight) throw new Error('empty image');
        item.sourceUrl = url;
        item.img = img;
        item.width = img.naturalWidth;
        item.height = img.naturalHeight;
      } catch (err) {
        URL.revokeObjectURL(url);
        item.loadError = '画像を読み込めませんでした（非対応の形式か、ファイルが破損している可能性があります）';
      }
    })();
  }
  return item.loadPromise;
}

function computeTargetSize(width, height, settings) {
  let targetWidth = width;
  let targetHeight = height;

  if (settings.mode === 'width') {
    if (!settings.noUpscale || settings.px < width) {
      targetWidth = settings.px;
      targetHeight = Math.max(1, Math.round((height * targetWidth) / width));
    }
  } else if (settings.mode === 'height') {
    if (!settings.noUpscale || settings.px < height) {
      targetHeight = settings.px;
      targetWidth = Math.max(1, Math.round((width * targetHeight) / height));
    }
  } else if (settings.mode === 'longest') {
    const longest = Math.max(width, height);
    if (!settings.noUpscale || settings.px < longest) {
      const scale = settings.px / longest;
      targetWidth = Math.max(1, Math.round(width * scale));
      targetHeight = Math.max(1, Math.round(height * scale));
    }
  } else if (settings.mode === 'percent') {
    const scale = settings.percent / 100;
    targetWidth = Math.max(1, Math.round(width * scale));
    targetHeight = Math.max(1, Math.round(height * scale));
  }

  return { width: targetWidth, height: targetHeight };
}

function renderToCanvas(img, targetWidth, targetHeight, fillWhite) {
  let src = img;
  let curWidth = img.naturalWidth;
  let curHeight = img.naturalHeight;

  while (curWidth > targetWidth * 2 && curHeight > targetHeight * 2) {
    const nextWidth = Math.max(targetWidth, Math.round(curWidth / 2));
    const nextHeight = Math.max(targetHeight, Math.round(curHeight / 2));
    const step = document.createElement('canvas');
    step.width = nextWidth;
    step.height = nextHeight;
    const stepCtx = step.getContext('2d');
    if (!stepCtx) throw new Error('キャンバスを初期化できませんでした');
    stepCtx.imageSmoothingEnabled = true;
    stepCtx.imageSmoothingQuality = 'high';
    stepCtx.drawImage(src, 0, 0, curWidth, curHeight, 0, 0, nextWidth, nextHeight);
    src = step;
    curWidth = nextWidth;
    curHeight = nextHeight;
  }

  const canvas = document.createElement('canvas');
  canvas.width = targetWidth;
  canvas.height = targetHeight;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('キャンバスを初期化できませんでした');
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  if (fillWhite) {
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, targetWidth, targetHeight);
  }
  ctx.drawImage(src, 0, 0, curWidth, curHeight, 0, 0, targetWidth, targetHeight);
  return canvas;
}

function canvasToBlob(canvas, type, quality) {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error('変換に失敗しました'));
    }, type, type === 'image/png' ? undefined : quality);
  });
}

async function encodeItem(item, settings) {
  const target = computeTargetSize(item.width, item.height, settings);
  if (target.width * target.height > MAX_OUTPUT_PIXELS) {
    throw new Error('出力サイズが大きすぎます');
  }

  const canvas = renderToCanvas(item.img, target.width, target.height, settings.type === 'image/jpeg');
  let blob;
  try {
    blob = await canvasToBlob(canvas, settings.type, settings.quality);
  } finally {
    canvas.width = 0;
    canvas.height = 0;
  }

  if (blob.type && blob.type !== settings.type) {
    if (settings.type === 'image/webp') {
      throw new Error('このブラウザはWebP保存に対応していません。JPEGかPNGを選んでください');
    }
    throw new Error('この形式では保存できませんでした');
  }

  return {
    blob,
    url: URL.createObjectURL(blob),
    width: target.width,
    height: target.height,
    size: blob.size,
    type: blob.type,
  };
}

/* ---------- Processing ---------- */

function scheduleProcess(delay = 160) {
  clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => {
    debounceTimer = null;
    processAll();
  }, delay);
}

async function processAll() {
  const settings = readSettings();
  applyValidationUI(settings);
  if (settings.error) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
    els.summaryText.textContent = getValidationMessage(settings);
    return;
  }

  const token = ++runId;
  if (!items.length) {
    refreshSummary();
    return;
  }

  const snapshot = items.slice();
  for (const item of snapshot) {
    if (item.removed) continue;
    if (item.loadError) {
      setItemError(item, item.loadError);
      continue;
    }
    markItemBusy(item);
  }
  refreshSummary();

  for (const item of snapshot) {
    if (token !== runId) return;
    if (item.removed) continue;
    if (item.loadError) continue;

    await ensureLoaded(item);
    if (token !== runId) return;
    if (item.removed) continue;

    if (item.loadError) {
      setItemError(item, item.loadError);
      refreshSummary();
      continue;
    }

    const ui = item.ui;
    item.status = 'processing';
    ui.originalSpec.textContent = `${item.width} × ${item.height} ・ ${formatBytes(item.file.size)}`;
    ui.status.textContent = '変換中…';
    ui.status.classList.remove('hidden', 'is-error');
    ui.saveBtn.disabled = true;
    if (!item.result) ui.thumb.classList.add('is-loading');
    refreshSummary();

    try {
      const result = await encodeItem(item, settings);
      if (token !== runId || item.removed) {
        URL.revokeObjectURL(result.url);
        continue;
      }
      applyResult(item, result);
    } catch (err) {
      if (token !== runId) return;
      if (item.removed) continue;
      setItemError(item, (err && err.message) || '変換に失敗しました');
    }
    refreshSummary();
  }

  if (token === runId) refreshSummary();
}

/* ---------- Download ---------- */

function getOutputName(item) {
  const type = (item.result && item.result.type) || els.format.value;
  const ext = EXT_BY_TYPE[type] || 'img';
  const base = item.file.name.replace(/\.[^.]+$/, '') || 'image';
  return `${base}-compressed.${ext}`;
}

function triggerDownload(url, filename) {
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function downloadItem(item) {
  if (!item.result) return;
  triggerDownload(item.result.url, getOutputName(item));
}

async function downloadAll() {
  if (downloadingAll) return;
  const targets = items.filter((it) => it.status === 'ready' && it.result);
  if (!targets.length) return;

  downloadingAll = true;
  els.downloadAll.disabled = true;
  try {
    for (const item of targets) {
      if (!item.result || item.removed) continue;
      triggerDownload(item.result.url, getOutputName(item));
      await sleep(160);
    }
  } finally {
    downloadingAll = false;
    refreshSummary();
  }
}

/* ---------- Events ---------- */

els.fileInput.addEventListener('change', (e) => {
  const files = e.target.files;
  addFiles(files);
  e.target.value = '';
});

['dragenter', 'dragover'].forEach((eventName) => {
  els.dropzone.addEventListener(eventName, (e) => {
    e.preventDefault();
    els.dropzone.classList.add('dragover');
  });
});
els.dropzone.addEventListener('dragleave', (e) => {
  if (!els.dropzone.contains(e.relatedTarget)) {
    els.dropzone.classList.remove('dragover');
  }
});
els.dropzone.addEventListener('drop', (e) => {
  e.preventDefault();
  els.dropzone.classList.remove('dragover');
  addFiles(e.dataTransfer ? e.dataTransfer.files : null);
});

window.addEventListener('dragover', (e) => {
  if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
    e.preventDefault();
  }
});
window.addEventListener('drop', (e) => {
  if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
    e.preventDefault();
    if (!els.dropzone.contains(e.target)) {
      setFileStatus('画像は「画像を選ぶ」エリアにドロップしてください。');
    }
  }
});

els.format.addEventListener('change', () => {
  updateQualityUI();
  handleSettingsChange();
});

els.quality.addEventListener('input', () => {
  updateQualityUI();
  scheduleProcess();
});

els.resizeMode.addEventListener('change', () => {
  updateResizeUI();
  handleSettingsChange();
});

els.resizePx.addEventListener('input', handleSettingsChange);
els.resizePercent.addEventListener('input', handleSettingsChange);
els.noUpscale.addEventListener('change', handleSettingsChange);

function handleSettingsChange() {
  const settings = readSettings();
  applyValidationUI(settings);
  if (settings.error) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
    els.summaryText.textContent = getValidationMessage(settings);
    return;
  }
  scheduleProcess();
}

els.clearAll.addEventListener('click', clearAllItems);
els.downloadAll.addEventListener('click', downloadAll);

/* ---------- Init ---------- */

updateQualityUI();
updateResizeUI();
refreshSummary();
