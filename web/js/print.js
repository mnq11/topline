// Toolbar of every printable document: print, or make a real PDF file that can be saved or shared (WhatsApp, email...) from a phone.
// Each A4 page is drawn on this device and packed into a PDF here; nothing is uploaded.
const start = () => {
  const printBtn = document.getElementById('printbtn');
  printBtn.addEventListener('click', () => window.print());
  const sheets = [...document.querySelectorAll('.sheet')], page = document.querySelector('.page, .w');
  if (!sheets.length && !page) return;                                   // barcode labels: print only
  let bar = printBtn.parentElement;
  if (bar === document.body) { bar = document.createElement('div'); bar.className = 'tools'; printBtn.before(bar); bar.append(printBtn); }
  const make = document.createElement('button'); make.type = 'button'; make.className = printBtn.className; make.id = 'pdfbtn';
  const LABEL = 'PDF · ملف'; make.textContent = LABEL; bar.prepend(make);

  const lib = () => window.html2canvas ? Promise.resolve() : new Promise((ok, bad) => { const s = document.createElement('script'); s.src = '/vendor/html2canvas-pro-2.6.9/html2canvas-pro.min.js'; s.onload = ok; s.onerror = bad; document.head.append(s); });
  const jpeg = (c, q) => new Promise((ok, bad) => c.toBlob(b => b ? b.arrayBuffer().then(a => ok({ data: new Uint8Array(a), w: c.width, h: c.height })) : bad(new Error('blob')), 'image/jpeg', q));
  const tools = el => el.classList && (el.classList.contains('tools') || el.classList.contains('act') || el.id === 'printbtn' || el.id === 'pdfbtn');

  async function pages(step) {
    const out = [];
    if (sheets.length) {
      const scale = sheets.length > 25 ? 1.5 : 2;
      for (let i = 0; i < sheets.length; i++) {
        step(i + 1, sheets.length);
        const c = await window.html2canvas(sheets[i], { scale, backgroundColor: '#ffffff', logging: false, windowWidth: 1000, ignoreElements: el => tools(el) || (el.classList && el.classList.contains('sheet') && el !== sheets[i]) });
        out.push(await jpeg(c, .85)); c.width = c.height = 0;
      }
      return out;
    }
    // one long document: drawn once at desktop width, then cut into A4 pages between rows, never through one
    const W = 900, scale = 2, cuts = [];
    step(1, 1);
    const c = await window.html2canvas(page, { scale, backgroundColor: '#ffffff', logging: false, windowWidth: W, ignoreElements: tools, onclone: (doc, el) => {
      const top = el.getBoundingClientRect().top;
      el.style.boxShadow = 'none'; el.style.margin = '0 auto';
      el.querySelectorAll('tr, p, h2, h3, .c, .foot, .top').forEach(x => cuts.push(x.getBoundingClientRect().bottom - top));
    } });
    const pageH = Math.floor(c.width * 297 / 210), marks = cuts.map(y => Math.round(y * scale)).sort((a, b) => a - b);
    let from = 0;
    while (from < c.height - 4) {
      let to = Math.min(from + pageH, c.height);
      if (to < c.height) { const best = marks.filter(y => y > from + pageH * .4 && y <= to).pop(); if (best) to = best; }
      const s = document.createElement('canvas'); s.width = c.width; s.height = pageH;
      const x = s.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, s.width, s.height); x.drawImage(c, 0, from, c.width, to - from, 0, 0, c.width, to - from);
      out.push(await jpeg(s, .9)); from = to;
    }
    return out;
  }

  // the smallest valid PDF: one A4 page per JPEG
  function pdf(imgs) {
    const enc = new TextEncoder(), parts = [], at = []; let len = 0;
    const put = x => { const b = typeof x === 'string' ? enc.encode(x) : x; parts.push(b); len += b.length; };
    const obj = (n, head, stream) => { at[n] = len; put(`${n} 0 obj\n${head}\n`); if (stream) { put('stream\n'); put(stream); put('\nendstream\n'); } put('endobj\n'); };
    put('%PDF-1.4\n');
    obj(1, '<</Type/Catalog/Pages 2 0 R>>');
    obj(2, `<</Type/Pages/Count ${imgs.length}/Kids[${imgs.map((_, i) => `${3 + i * 3} 0 R`).join(' ')}]>>`);
    imgs.forEach((m, i) => {
      const p = 3 + i * 3, draw = enc.encode('q 595.28 0 0 841.89 0 0 cm /I Do Q');
      obj(p, `<</Type/Page/Parent 2 0 R/MediaBox[0 0 595.28 841.89]/Resources<</XObject<</I ${p + 1} 0 R>>>>/Contents ${p + 2} 0 R>>`);
      obj(p + 1, `<</Type/XObject/Subtype/Image/Width ${m.w}/Height ${m.h}/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length ${m.data.length}>>`, m.data);
      obj(p + 2, `<</Length ${draw.length}>>`, draw);
    });
    const x = len, n = 3 + imgs.length * 3;
    put(`xref\n0 ${n}\n0000000000 65535 f \n` + Array.from({ length: n - 1 }, (_, i) => String(at[i + 1]).padStart(10, '0') + ' 00000 n \n').join('') + `trailer\n<</Size ${n}/Root 1 0 R>>\nstartxref\n${x}\n%%EOF`);
    return new Blob(parts, { type: 'application/pdf' });
  }

  make.addEventListener('click', async () => {
    make.disabled = true; make.textContent = '…';
    try {
      await lib(); if (document.fonts) await document.fonts.ready;
      document.querySelectorAll('img[loading=lazy]').forEach(i => { i.loading = 'eager'; });
      const blob = pdf(await pages((i, n) => { make.textContent = n > 1 ? `${i} / ${n}` : '…'; }));
      const name = document.title.replace(/[^\p{L}\p{N} ._-]+/gu, ' ').replace(/\s+/g, ' ').trim() + '.pdf', file = new File([blob], name, { type: 'application/pdf' });
      const a = document.createElement('a'); a.className = printBtn.className; a.href = URL.createObjectURL(blob); a.download = name; a.id = 'pdfsave'; a.textContent = 'Download · تنزيل';
      make.replaceWith(a);
      // phones only allow sharing straight after a tap, so it is its own button once the file is ready
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        const s = document.createElement('button'); s.type = 'button'; s.className = printBtn.className; s.id = 'pdfshare'; s.textContent = 'Share · مشاركة';
        s.addEventListener('click', () => navigator.share({ files: [file], title: document.title }).catch(() => {})); a.before(s);
      } else a.click();
    } catch (e) { console.error(e); make.disabled = false; make.textContent = LABEL; alert('The PDF could not be made on this device. Use Print and choose "Save as PDF".\nتعذّر إنشاء الملف. استخدم الطباعة ثم «حفظ بصيغة PDF».'); }
  });
};
// the script tag stands above the pages
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
