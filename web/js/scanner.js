// Barcode reading with the phone or laptop camera. Uses the browser's own reader where there is one (Android Chrome) and a reader
// kept on our server otherwise (iPhone, desktop). The picture never leaves the device; only the decoded number is looked up.
import { t } from './i18n.js';
import { api, errMsg } from './api.js';
import { h, btn, modal, toast, clear, pill, prodCell, empty } from './ui.js';

const LIB = '/vendor/zxing-wasm-3.1.9/';
const NATIVE = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'code_39', 'itf', 'qr_code', 'data_matrix'];
const ZX = ['EAN13', 'EAN8', 'UPCA', 'UPCE', 'Code128', 'Code39', 'ITF', 'DataBar', 'DataBarExp', 'QRCode', 'DataMatrix'];
let zx = null;

function loadZxing() {
  zx = zx || new Promise((ok, bad) => {
    const s = h('script', { src: LIB + 'reader.js' });
    s.onload = async () => { try { await window.ZXingWASM.prepareZXingModule({ overrides: { locateFile: f => LIB + f }, fireImmediately: true }); ok(window.ZXingWASM); } catch (e) { bad(e); } };
    s.onerror = bad; document.head.append(s);
  }).catch(e => { zx = null; throw e; });
  return zx;
}
async function makeReader() {
  if ('BarcodeDetector' in window) {
    try {
      const have = await window.BarcodeDetector.getSupportedFormats();
      if (have.includes('ean_13') && have.includes('code_128')) {
        const d = new window.BarcodeDetector({ formats: NATIVE.filter(f => have.includes(f)) });
        return async canvas => { const r = await d.detect(canvas); return r.length ? r[0].rawValue : null; };
      }
    } catch (e) { /* fall through to our own reader */ }
  }
  const lib = await loadZxing();
  return async canvas => {
    const img = canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, canvas.width, canvas.height);
    const r = await lib.readBarcodes(img, { formats: ZX, tryHarder: true, maxNumberOfSymbols: 1 });
    return r.length && r[0].isValid !== false ? r[0].text : null;
  };
}
let audio = null;
function beep() {
  try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); const o = audio.createOscillator(), g = audio.createGain(); o.frequency.value = 1100; g.gain.value = 0.08; o.connect(g).connect(audio.destination); o.start(); o.stop(audio.currentTime + 0.09); } catch (e) { /* silent */ }
  if (navigator.vibrate) navigator.vibrate(60);
}

/* onCode(code) -> node or text shown under the picture. The camera stays open, so several products can be read one after the other. */
export function openScanner({ onCode, title }) {
  const video = h('video', { playsinline: '', muted: '', autoplay: '' }); video.muted = true;
  const msg = h('div', { class: 'muted' }, t('scan.starting')), log = h('div', { class: 'stack', style: { gap: '8px' }, 'aria-live': 'polite' });
  const manual = h('input', { dir: 'ltr', inputmode: 'text', placeholder: t('scan.manualPh'), autocomplete: 'off', 'aria-label': t('scan.manual') });
  const file = h('input', { type: 'file', accept: 'image/*', capture: 'environment', hidden: true });
  const torch = btn(t('scan.light'), { small: true }); torch.hidden = true;
  const frame = h('div', { class: 'scanbox' }, video, h('div', { class: 'aim' }));
  let stream = null, stopped = false, read = null, last = '', lastAt = 0, busy = false;

  async function got(code) {
    const now = Date.now();
    if (busy || (code === last && now - lastAt < 2500)) { if (code === last) lastAt = now; return; }      // the same label held in view counts once
    busy = true; last = code; beep();
    frame.classList.add('hit'); setTimeout(() => frame.classList.remove('hit'), 350);
    try { const out = await onCode(code); if (out) { log.prepend(h('div', {}, out)); while (log.children.length > 4) log.lastChild.remove(); } }
    finally { busy = false; lastAt = Date.now(); }
  }
  async function loop() {
    const c = document.createElement('canvas');
    while (!stopped) {
      if (video.readyState >= 2 && video.videoWidth && !busy && !document.hidden) {
        // only the aimed band is read: faster, and it does not pick up the label next to it
        const vw = video.videoWidth, vh = video.videoHeight, w = Math.round(vw * 0.9), hh = Math.round(vh * 0.6), k = Math.min(1, 1100 / w);
        c.width = Math.round(w * k); c.height = Math.round(hh * k);
        c.getContext('2d', { willReadFrequently: true }).drawImage(video, (vw - w) / 2, (vh - hh) / 2, w, hh, 0, 0, c.width, c.height);
        try { const code = await read(c); if (code && !stopped) await got(code); } catch (e) { /* one bad frame */ }
      }
      await new Promise(r => setTimeout(r, 120));
    }
  }
  async function start() {
    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw Object.assign(new Error(), { name: 'Insecure' });
      stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } } });
      if (stopped) return stop();
      video.srcObject = stream; await video.play().catch(() => {});
      const track = stream.getVideoTracks()[0], caps = track.getCapabilities ? track.getCapabilities() : {};
      if (caps.focusMode && caps.focusMode.includes('continuous')) track.applyConstraints({ advanced: [{ focusMode: 'continuous' }] }).catch(() => {});
      if (caps.torch) { let on = false; torch.hidden = false; torch.onclick = () => { on = !on; track.applyConstraints({ advanced: [{ torch: on }] }).catch(() => {}); }; }
      read = await makeReader();
      msg.textContent = t('scan.aim');
      loop();
    } catch (e) {
      frame.hidden = true; msg.className = 'notice warn';
      msg.textContent = t(e.name === 'NotAllowedError' ? 'scan.denied' : e.name === 'NotFoundError' ? 'scan.noCamera' : e.name === 'Insecure' ? 'scan.insecure' : 'scan.failed');
    }
  }
  function stop() { stopped = true; if (stream) stream.getTracks().forEach(x => x.stop()); stream = null; }

  file.addEventListener('change', async () => {
    const f = file.files[0]; file.value = ''; if (!f) return;
    try {
      const bmp = await createImageBitmap(f), k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height)), c = document.createElement('canvas');
      c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k); c.getContext('2d', { willReadFrequently: true }).drawImage(bmp, 0, 0, c.width, c.height);
      read = read || await makeReader();
      const code = await read(c); last = '';
      if (code) await got(code); else toast(t('scan.notFound'), 'warn');
    } catch (e) { toast(t('scan.notFound'), 'bad'); }
  });
  const send = () => { const v = manual.value.trim(); if (v) { manual.value = ''; last = ''; got(v); } };
  manual.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
  const m = modal({ title: title || t('scan.title'), onClose: stop, body: h('div', { class: 'stack' }, frame, h('div', { class: 'row between' }, msg, torch), log,
    h('div', { class: 'row' }, h('div', { class: 'grow' }, manual), btn(t('scan.add'), { onclick: send })), h('div', {}, btn(t('scan.photo'), { small: true, icon: 'scan', onclick: () => file.click() }), file)),
    footer: close => [btn(t('scan.done'), { kind: 'primary', onclick: close })] });
  start();
  return m;
}

/* Looks every code up as a product. onProduct(product, scan) returns the text to show. Staff can tie an unknown barcode to a product. */
export function scanProducts(ctx, { title, onProduct }) {
  const canLink = ['admin', 'warehouse'].includes(ctx.S.user.role);
  return openScanner({ title, onCode: async code => {
    try {
      const r = await api.get('/scan?code=' + encodeURIComponent(code));
      const text = await onProduct(r.product, r);
      return text ? h('div', { class: 'row between scanrow' }, prodCell(r.product.sku, r.product.name, code), pill(text, 'ok')) : null;
    } catch (e) {
      if (e.code !== 'code_unknown') return h('div', { class: 'notice bad' }, errMsg(e));
      return h('div', { class: 'notice warn' }, t('scan.unknown', { code }), ' ', canLink ? btn(t('scan.link'), { small: true, onclick: () => linkCode(code) }) : null);
    }
  } });
}
async function linkCode(code) {
  const products = await api.get('/products');
  const list = h('div', { class: 'stack', style: { gap: '6px', maxHeight: '45vh', overflow: 'auto' } }), kind = h('select', {}, h('option', { value: 'unit' }, t('scan.kUnit')), h('option', { value: 'carton' }, t('scan.kCarton')));
  const search = h('input', { type: 'search', placeholder: t('cat.search') });
  const draw = () => {
    const q = search.value.trim().toLowerCase(), hit = products.filter(p => !q || (p.name + ' ' + p.sku + ' ' + (p.name_ar || '')).toLowerCase().includes(q)).slice(0, 30);
    clear(list).append(...(hit.length ? hit.map(p => h('div', { class: 'row between' }, prodCell(p.sku, p.name, p.sku), btn(t('scan.choose'), { small: true, onclick: async () => {
      try { await api.post('/scan/link', { code, product_id: p.id, kind: kind.value }); toast(t('scan.linked', { name: p.name }), 'ok'); m.close(); } catch (e) { toast(errMsg(e), 'bad'); }
    } }))) : [empty('🔎', t('common.noResults'))]));
  };
  search.addEventListener('input', draw);
  const m = modal({ title: t('scan.link') + ' — ' + code, body: h('div', { class: 'stack' }, h('label', { class: 'f' }, t('scan.kind'), kind), search, list) });
  draw();
}
