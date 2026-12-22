// Public front page. Arabic text lives in the HTML (so it works without scripts and is what search engines read);
// English is applied from the table below. Products are shown as transparent cut-outs (media/cutouts, made by tools/make_cutouts.py).
const LS = 'topline.lang';   // same key as the ordering system, so the language chosen here follows you into it

// an old bookmark such as /#/dashboard still lands in the system
const toApp = () => { if (/^#\/./.test(location.hash)) location.replace('/app' + location.hash); };
toApp(); window.addEventListener('hashchange', toApp);

const EN = {
  skip: 'Skip to content',
  'nav.label': 'Main menu', 'nav.menu': 'Menu', 'nav.about': 'About us', 'nav.range': 'Our range', 'nav.why': 'Why Topline', 'nav.how': 'How it works', 'nav.contact': 'Contact', 'nav.signin': 'Sign in',
  'hero.eyebrow': 'Birmingham · United Kingdom · Wholesale & distribution',
  'hero.title': 'The taste of home, at wholesale scale',
  'hero.lead': 'Topline Trading & Distribution supplies authentic Yemeni and Arab groceries, from rice, ghee, dates and spices to drinks and fragrances, to shops, restaurants and distributors across the United Kingdom.',
  'hero.cta1': 'Open a trade account', 'hero.cta2': 'Browse the range', 'hero.c1': 'VAT registered', 'hero.c2': 'Scheduled delivery', 'hero.c3': 'Arabic & English', 'hero.stage': 'Topline products', 'reel.prev': 'Previous product', 'reel.next': 'Next product',
  'stats.label': 'Topline in numbers', 'stats.products': 'products in the catalogue', 'stats.cats': 'product categories', 'stats.online': 'online ordering, any time', 'stats.uk': 'delivery within the UK',
  'about.kicker': 'About us', 'about.title': 'We know the market because we come from it',
  'about.p1': 'Topline Trading & Distribution Ltd is a wholesale company based in Birmingham. We import and distribute the Yemeni and Arab kitchen and home: rice, ghee, oils, dates, spices, tea, juices, soft drinks and snacks, plus perfumes, incense and handicrafts.',
  'about.p2': 'We pair real knowledge of what your customers ask for with a modern online ordering platform, so prices, stock and invoices are in front of you at any hour and your goods arrive with clear expiry dates.',
  'about.more': 'See what sets us apart',
  'aud.1.t': 'Shops and grocers', 'aud.1.d': 'Varied shelves of the lines your customers ask for every week, in quantities that suit your shop.',
  'aud.2.t': 'Restaurants and catering', 'aud.2.d': 'Rice, ghee, oils and spices in carton packs, with dependable supply.',
  'aud.3.t': 'Distributors and wholesalers', 'aud.3.d': 'Special distributor pricing, quantity tiers and flexible credit limits.',
  'range.kicker': 'Our range', 'range.title': 'Explore our range', 'range.sub': 'Pick a category, then move over the product to zoom in on the pack.',
  'range.zoom': 'Move over the picture to zoom', 'range.items.label': 'Products in this category', 'range.list': 'Product categories', 'range.items': 'products',
  'why.kicker': 'Why Topline', 'why.title': 'A supply partner that saves you time and effort',
  'why.1.t': 'Authentic, wide range', 'why.1.d': 'A broad choice of the brands your customers know, from staples to perfumes and incense.',
  'why.2.t': 'Expiry under control', 'why.2.d': 'We track batches and expiry dates and ship the oldest first, so you receive goods with clear dates.',
  'why.3.t': 'Clear trade pricing', 'why.3.d': 'Quantity tiers and prices specific to your account, shown before you order and in pounds sterling.',
  'why.4.t': 'Accounting-ready invoices', 'why.4.d': 'VAT invoices, statements and credit notes online, ready to print and export.',
  'why.5.t': 'Organised delivery', 'why.5.d': 'Scheduled delivery routes and a delivery note for every order, with your order status tracked step by step.',
  'why.6.t': 'Order your way', 'why.6.d': 'From the website or on WhatsApp, in Arabic or English, with a team that answers.',
  'how.kicker': 'How it works', 'how.title': 'From order to your door in four steps',
  'how.1.t': 'Open a trade account', 'how.1.d': 'Get in touch and we activate your account as a shop, restaurant or distributor.',
  'how.2.t': 'Browse and order', 'how.2.d': 'A catalogue with photos, your own prices and live stock availability.',
  'how.3.t': 'We pick and deliver', 'how.3.d': 'We prepare your order from the warehouse and deliver on a scheduled day with a delivery note.',
  'how.4.t': 'Track and pay', 'how.4.d': 'Your invoices, statement and payments in one place.',
  'contact.kicker': 'Contact us', 'contact.title': 'Ready to stock your shelves?', 'contact.lead': 'Message us on WhatsApp or call, and we will open a trade account and send you the price catalogue.',
  'contact.wa': 'WhatsApp', 'contact.call': 'Call us', 'contact.addr': 'Address', 'contact.phone': 'Phone', 'contact.vat': 'VAT number', 'contact.acct': 'Already have an account?',
  'foot.tag': 'Yemeni and Arab wholesale in the United Kingdom.', 'foot.nav': 'Footer', 'foot.rights': 'All rights reserved',
};
const WA_MSG = { ar: 'مرحباً، أرغب بفتح حساب جملة لدى توبلاين.', en: 'Hello, I would like to open a trade account with Topline.' };
const TITLE = { ar: document.title, en: 'Topline Trading & Distribution — Yemeni & Arab wholesale in the UK' };

let lang = 'ar';
try { lang = localStorage.getItem(LS) === 'en' ? 'en' : 'ar'; } catch (e) { /* storage blocked */ }
let DATA = null;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
document.documentElement.classList.add('js');
const reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

// remember the Arabic originals once, then swap
$$('[data-i18n]').forEach(el => { el.dataset.ar = el.textContent; });
$$('[data-i18n-attr]').forEach(el => { const [a, k] = el.dataset.i18nAttr.split(':'); el.dataset.arAttr = el.getAttribute(a) || ''; el.dataset.attrName = a; el.dataset.attrKey = k; });

function applyLang() {
  document.documentElement.lang = lang; document.documentElement.dir = lang === 'en' ? 'ltr' : 'rtl';
  $$('[data-i18n]').forEach(el => { el.textContent = lang === 'en' ? (EN[el.dataset.i18n] ?? el.dataset.ar) : el.dataset.ar; });
  $$('[data-i18n-attr]').forEach(el => { el.setAttribute(el.dataset.attrName, lang === 'en' ? (EN[el.dataset.attrKey] ?? el.dataset.arAttr) : el.dataset.arAttr); });
  document.title = TITLE[lang];
  $('#langLabel').textContent = lang === 'en' ? 'العربية' : 'English';
  $('#lang').setAttribute('aria-label', lang === 'en' ? 'التبديل إلى العربية' : 'Switch to English');
  fillData();
}

// ---------- data from the server (public, no prices) ----------
const waNumber = phone => {
  const first = String(phone || '').split('/')[0].replace(/[^\d+]/g, '');
  return first.replace(/^\+/, '').replace(/^0/, '44');
};
function fillData() {
  const c = DATA && DATA.company ? DATA.company : null;
  const phone = (c && c.phone) || '+44 7881 484 338 / +44 7752 133 299';
  const num = waNumber(phone);
  const text = encodeURIComponent(WA_MSG[lang]);
  $('#wa').href = 'https://wa.me/' + num + '?text=' + text;
  $('#tel').href = 'tel:+' + num;
  $('#ctaAccount').href = '#contact';
  $('#phones').textContent = phone;
  if (c && c.address) $('#addr').textContent = c.address;
  if (c && c.vat_no) { $('#vat').textContent = c.vat_no; $('#vatRow').hidden = false; }
  if (DATA) { renderRange(); if (reelItems.length) layoutReel(); }
}
const pname = (o, l = lang) => (l === 'ar' ? (o.name_ar || o.name) : o.name);

// ---------- header ----------
const top = $('#top'), burger = $('#burger');
const onScroll = () => top.classList.toggle('scrolled', window.scrollY > 24);
onScroll(); window.addEventListener('scroll', onScroll, { passive: true });
const closeMenu = () => { top.classList.remove('open'); burger.setAttribute('aria-expanded', 'false'); burger.firstElementChild.firstElementChild.setAttribute('href', '#i-menu'); };
burger.addEventListener('click', () => {
  const open = !top.classList.contains('open');
  top.classList.toggle('open', open); burger.setAttribute('aria-expanded', String(open));
  burger.firstElementChild.firstElementChild.setAttribute('href', open ? '#i-x' : '#i-menu');
});
$$('#nav a').forEach(a => a.addEventListener('click', closeMenu));
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenu(); });
$('#lang').addEventListener('click', () => {
  lang = lang === 'en' ? 'ar' : 'en';
  try { localStorage.setItem(LS, lang); } catch (e) { /* ignore */ }
  applyLang();
});
// highlight the section being read
const links = new Map($$('#nav a').map(a => [a.getAttribute('href').slice(1), a]));
if ('IntersectionObserver' in window) {
  const spy = new IntersectionObserver(es => es.forEach(e => { const a = links.get(e.target.id); if (a) a.classList.toggle('on', e.isIntersecting); }), { rootMargin: '-45% 0px -50% 0px' });
  links.forEach((_, id) => { const s = document.getElementById(id); if (s) spy.observe(s); });
}
// already signed in? the button takes you straight back to your work
fetch('/api/v1/auth/me', { credentials: 'same-origin' }).then(r => (r.ok ? r.json() : null)).then(me => {
  if (!me || !me.account) return;
  for (const el of [$('#signin'), $('#signin2')]) { el.href = '/app#/dashboard'; el.dataset.i18n = 'nav.open'; el.dataset.ar = 'افتح لوحتي'; }
  EN['nav.open'] = 'Open my dashboard'; applyLang();
}).catch(() => { /* offline or signed out */ });

// ---------- reveal + counters ----------
$$('.rv').forEach((el, i) => { el.style.setProperty('--d', ((i % 4) * 0.08) + 's'); });
if ('IntersectionObserver' in window && !reduced) {
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } }), { threshold: 0.12, rootMargin: '0px 0px -6% 0px' });
  $$('.rv').forEach(el => io.observe(el));
} else $$('.rv').forEach(el => el.classList.add('in'));
function countUp(el, to) {
  if (reduced) { el.textContent = to; return; }
  const t0 = performance.now(), dur = 1400;
  const step = t => { const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3); el.textContent = Math.round(to * e); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
function watchCount(el, to) {
  el.dataset.count = to; el.textContent = to;
  if (!('IntersectionObserver' in window) || reduced) return;
  el.textContent = 0;
  const io = new IntersectionObserver(es => { if (es[0].isIntersecting) { io.disconnect(); countUp(el, to); } }, { threshold: 0.6 });
  io.observe(el);
}

// ---------- products as transparent cut-outs ----------
const cutout = p => { const i = new Image(); i.decoding = 'async'; i.alt = ''; i.src = '/media/cutouts/' + encodeURIComponent(p.sku) + '.webp'; i.onerror = () => { i.onerror = null; i.src = p.image; }; return i; };

// hero: a cover-flow of products (tilted, scaled and faded by distance from the centre)
let reelAt = 0, reelTimer = 0, reelItems = [];
function renderReel() {
  const reel = $('#reel'); reel.textContent = ''; reelItems = [];
  const list = (DATA.showcase || []).slice(0, window.innerWidth < 640 ? 5 : 7);
  list.forEach((p, k) => {
    const f = document.createElement('figure'); f.className = 'rl'; f.append(cutout(p));
    f.addEventListener('click', () => { if (k !== reelAt) { reelAt = k; layoutReel(); restartReel(); } });
    reel.append(f); reelItems.push({ f, p });
  });
  layoutReel();
}
function layoutReel() {
  const n = reelItems.length; if (!n) return;
  reelItems.forEach(({ f }, k) => {
    let d = k - reelAt; if (d > n / 2) d -= n; if (d < -n / 2) d += n;
    f.style.setProperty('--d', d); f.style.setProperty('--a', Math.abs(d));
    f.dataset.far = Math.abs(d) > 2 ? '1' : '0'; f.setAttribute('aria-hidden', d === 0 ? 'false' : 'true');
  });
  const p = reelItems[reelAt].p; $('#reelCap').textContent = pname(p) + ' · ' + (lang === 'ar' ? p.category_ar : p.category_en);
}
const stepReel = s => { const n = reelItems.length; if (!n) return; reelAt = (reelAt + s + n) % n; layoutReel(); };
function restartReel() { clearInterval(reelTimer); if (!reduced && reelItems.length > 1) reelTimer = setInterval(() => { if (!document.hidden) stepReel(1); }, 3600); }
function watchReel() {
  const stage = $('#heroStage');
  $('#reelNext').addEventListener('click', () => { stepReel(1); restartReel(); });
  $('#reelPrev').addEventListener('click', () => { stepReel(-1); restartReel(); });
  stage.addEventListener('pointerenter', () => clearInterval(reelTimer)); stage.addEventListener('pointerleave', restartReel);
  stage.addEventListener('focusin', () => clearInterval(reelTimer)); stage.addEventListener('focusout', restartReel);
  let x0 = null;
  stage.addEventListener('pointerdown', e => { x0 = e.clientX; });
  stage.addEventListener('pointerup', e => { if (x0 !== null && Math.abs(e.clientX - x0) > 45) { stepReel(e.clientX < x0 ? 1 : -1); restartReel(); } x0 = null; });
  restartReel();
}

// category explorer: the category's lead product big, the rest as a row of thumbnails; moving over the picture zooms it
let selected = 0, pick = 0;
function renderRange() {
  const list = $('#xList'); const cats = DATA.categories || [];
  list.textContent = '';
  cats.forEach((c, i) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'xitem'; b.setAttribute('role', 'option'); b.setAttribute('aria-selected', String(i === selected)); b.dataset.i = i;
    const s = document.createElement('span'); s.textContent = lang === 'ar' ? c.name_ar : c.name_en;
    const n = document.createElement('small'); n.textContent = c.n + ' ' + (lang === 'en' ? EN['range.items'] : 'منتج');
    b.append(cutout(c.lead), s, n);
    b.addEventListener('click', () => select(i));
    list.append(b);
  });
  list.onkeydown = e => {
    const k = { ArrowDown: 1, ArrowRight: lang === 'ar' ? -1 : 1, ArrowLeft: lang === 'ar' ? 1 : -1, ArrowUp: -1 }[e.key];
    if (k) { e.preventDefault(); const j = (selected + k + cats.length) % cats.length; select(j); list.children[j].focus(); }
  };
  info();
}
function info() {
  const c = DATA.categories[selected]; if (!c) return;
  const items = c.items || [c.lead], p = items[Math.min(pick, items.length - 1)];
  $('#xName').textContent = pname(p);
  $('#xMeta').textContent = (lang === 'ar' ? c.name_ar : c.name_en) + (p.pack_desc ? ' · ' + p.pack_desc : '');
  const f = $('#xFlat'); f.textContent = '';
  const i = cutout(p); i.alt = pname(p); i.className = 'xpic'; f.append(i);
  const th = $('#xThumbs'); th.textContent = '';
  th.hidden = items.length < 2;
  items.forEach((q, k) => {
    const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'option'); b.setAttribute('aria-selected', String(k === pick)); b.title = pname(q);
    b.append(cutout(q)); b.addEventListener('click', () => { pick = k; info(); });
    th.append(b);
  });
}
function select(i) {
  selected = i; pick = 0;
  $$('#xList .xitem').forEach((b, k) => b.setAttribute('aria-selected', String(k === i)));
  info();
}
function watchZoom() {
  const st = $('#xStage');
  const set = e => {
    const im = $('.xpic', st); if (!im) return; const r = im.getBoundingClientRect();
    im.style.transformOrigin = ((e.clientX - r.left) / r.width * 100).toFixed(1) + '% ' + ((e.clientY - r.top) / r.height * 100).toFixed(1) + '%';
  };
  st.addEventListener('pointermove', e => { if (e.pointerType === 'mouse') { set(e); st.classList.add('zoom'); } });
  st.addEventListener('pointerleave', () => st.classList.remove('zoom'));
  st.addEventListener('click', e => { if (e.target.closest('.xthumbs') || e.pointerType === 'mouse') return; set(e); st.classList.toggle('zoom'); });   // touch: tap to zoom, tap again to release
}

function renderMarquee() {
  const names = (DATA.categories || []).map(c => (lang === 'ar' ? c.name_ar : c.name_en));
  const m = $('#marquee'); m.textContent = '';
  for (let k = 0; k < 2; k++) {                       // two identical halves, so the loop is seamless
    const half = document.createElement('div'); half.className = 'half';
    names.forEach(n => { const s = document.createElement('span'); s.textContent = n; half.append(s); });
    m.append(half);
  }
}

// ---------- boot ----------
$('#year').textContent = new Date().getFullYear();
applyLang();
fetch('/api/v1/public/landing').then(r => (r.ok ? r.json() : Promise.reject(r.status))).then(d => {
  DATA = d;
  watchCount($('#stP'), d.stats.products); watchCount($('#stC'), d.stats.categories);
  fillData(); renderMarquee(); renderReel(); watchReel(); watchZoom();
}).catch(() => { $('#range').hidden = true; });
$('#lang').addEventListener('click', () => { if (DATA) renderMarquee(); });
