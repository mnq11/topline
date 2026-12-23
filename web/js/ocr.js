// Reads the text on a photographed receipt inside the browser (Tesseract, English). The photo is not sent to any outside service.
const DIR = '/vendor/tesseract-7.0.0';
const SIMD = new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, 1, 5, 1, 96, 0, 1, 123, 3, 2, 1, 0, 10, 10, 1, 8, 0, 65, 0, 253, 15, 253, 98, 11]);
let worker = null, onProgress = null;

async function getWorker() {
  if (worker) return worker;
  const { default: T } = await import(DIR + '/tesseract.esm.min.js');
  const core = WebAssembly.validate(SIMD) ? 'tesseract-core-simd-lstm.wasm.js' : 'tesseract-core-lstm.wasm.js';
  worker = await T.createWorker('eng', 1, { workerPath: DIR + '/worker.min.js', corePath: DIR + '/' + core, langPath: DIR, workerBlobURL: false,
    logger: m => onProgress && onProgress(m.status === 'recognizing text' ? 0.3 + 0.7 * m.progress : 0.3 * (m.progress || 0)) });
  return worker;
}

function draw(bitmap, max, gray) {
  const k = Math.min(1, max / Math.max(bitmap.width, bitmap.height));
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(bitmap.width * k)); c.height = Math.max(1, Math.round(bitmap.height * k));
  const x = c.getContext('2d');
  x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height);
  if (gray) x.filter = 'grayscale(1) contrast(1.15)';
  x.drawImage(bitmap, 0, 0, c.width, c.height);
  return c;
}

async function open(file) {
  try { return await createImageBitmap(file, { imageOrientation: 'from-image' }); } catch (e) { /* older browsers */ }
  return new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => bad(new Error('bad_image')); const r = new FileReader(); r.onload = () => { i.src = r.result; }; r.onerror = bad; r.readAsDataURL(file); });
}

// Photo -> JPEG small enough to store (about 1 MB) as a data URL.
export async function shrink(file) {
  const bmp = await open(file);
  for (const [max, q] of [[2000, .82], [1700, .75], [1400, .7], [1100, .6]]) {
    const url = draw(bmp, max).toDataURL('image/jpeg', q);
    if (url.length < 1500000) return { url, bitmap: bmp };
  }
  throw new Error('too_large');
}

export async function readText(bitmap, progress) {
  onProgress = progress;
  const w = await getWorker();
  const { data } = await w.recognize(draw(bitmap, 2400, true));
  return data.text;
}
