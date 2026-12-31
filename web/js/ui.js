// Small UI toolkit: element builder, formatters, badges, modal, toast.
import { t, getLang } from './i18n.js';

// Native append/prepend turn null/false into the visible words "null"/"false"; skip them like h() does.
for (const m of ['append', 'prepend']) {
  const native = Element.prototype[m];
  Element.prototype[m] = function (...nodes) { return native.apply(this, nodes.filter(n => n != null && n !== false)); };
}

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'for') el.htmlFor = v;
    else if (k in el && !k.includes('-')) { try { el[k] = v; } catch (e) { el.setAttribute(k, v); } }
    else el.setAttribute(k, v === true ? '' : v);
  }
  if ((tag === 'input' || tag === 'select' || tag === 'textarea') && props && props.placeholder && !el.hasAttribute('aria-label')) el.setAttribute('aria-label', props.placeholder);
  if (props && typeof props.class === 'string' && /\bnotice\b/.test(props.class) && /\bbad\b/.test(props.class)) el.setAttribute('role', 'alert');
  append(el, kids);
  return el;
}
export function append(el, kids) {
  for (const k of [].concat(...kids.map(x => Array.isArray(x) ? x.flat(Infinity) : [x]))) {
    if (k == null || k === false) continue;
    el.append(k.nodeType ? k : document.createTextNode(String(k)));
  }
  return el;
}
export const $ = (sel, root = document) => root.querySelector(sel);
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function debounce(fn, ms = 200) { let id; return (...a) => { clearTimeout(id); id = setTimeout(() => fn(...a), ms); }; }

// ---- icons (static strings only) ----
const ICONS = {
  dashboard: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  catalog: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  neworder: '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
  orders: '<path d="M9 4h6a1 1 0 0 1 1 1v1H8V5a1 1 0 0 1 1-1z"/><path d="M8 6H6a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1h-2"/><path d="M9 12h6M9 16h4"/>',
  backorders: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  outbox: '<path d="M3 7l9 6 9-6"/><rect x="3" y="5" width="18" height="14" rx="2"/>',
  system: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  fleet: '<path d="M3 15V8h11v7"/><path d="M14 11h4l3 3v1h-7"/><circle cx="7" cy="17" r="1.8"/><circle cx="17" cy="17" r="1.8"/>',
  cube: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
  cart: '<path d="M6 6h15l-1.5 9h-12z"/><path d="M6 6L5 3H2"/><circle cx="9" cy="20" r="1.5"/><circle cx="18" cy="20" r="1.5"/>',
  offers: '<path d="M3 12l9-9h7a2 2 0 0 1 2 2v7l-9 9z"/><path d="M9.5 14.500l5-5"/><circle cx="10" cy="10.500" r=".8"/><circle cx="14" cy="13.500" r=".8"/>',
  profits: '<circle cx="12" cy="12" r="9"/><path d="M15 8.500a3 3 0 0 0-5.500 1.500v6M8 16h7M8 12.500h5"/>',
  scan: '<path d="M4 7V5a1 1 0 0 1 1-1h2M17 4h2a1 1 0 0 1 1 1v2M20 17v2a1 1 0 0 1-1 1h-2M7 20H5a1 1 0 0 1-1-1v-2"/><path d="M8 8v8M11 8v8M14 8v8M17 8v8"/>',
  warehouseops: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 3h6v3H9z"/><path d="M8.500 12l2 2 4-4M8.500 17h7"/>',
  pos: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 11h2M12 11h2M16 11h0M8 15h2M12 15h2M16 15h0"/>',
  whatsapp: '<path d="M21 12a8 8 0 0 1-12 6.9L3 20l1.2-5.6A8 8 0 1 1 21 12z"/><path d="M9 9.5c0 3 2.5 5.5 5.5 5.5l1-1.5-2-1-.8.8c-.8-.4-1.5-1.100-1.900-1.900l.8-.8-1-2z"/>',
  integrations: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  cashflow: '<path d="M4 20V10M10 20V4M16 20v-8M21 20H3"/>',
  crm: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1"/>',
  support: '<path d="M21 12a8 8 0 0 1-11.5 7.2L4 20l1-4.4A8 8 0 1 1 21 12z"/><path d="M9 11h6M9 14h4"/>',
  production: '<path d="M3 21V9l6 4V9l6 4V5h4v16z"/><path d="M7 17h2M12 17h2M17 17h0"/>',
  hr: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><circle cx="17" cy="9" r="2.5"/><path d="M17 14.5a5 5 0 0 1 4.5 5"/>',
  quality: '<path d="M10 3v11a4 4 0 1 0 4 0V3z"/><path d="M12 9v6"/>',
  maintenance: '<path d="M14 6l4 4-9 9H5v-4z"/><path d="M12 8l4 4"/>',
  deliveries: '<path d="M2 6h11v10H2z"/><path d="M13 9h4l3 3v4h-7z"/><circle cx="6" cy="18" r="1.6"/><circle cx="17" cy="18" r="1.6"/>',
  expenses: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/>',
  chevD: '<path d="M6 9l6 6 6-6"/>',
  chevL: '<path d="M15 5l-7 7 7 7"/>',
  chevR: '<path d="M9 5l7 7-7 7"/>',
  receivables: '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
  accounting: '<path d="M5 3h14v18H5z"/><path d="M8 7h8M8 11h3M13 11h3M8 15h3M13 15h3"/>',
  upload: '<path d="M12 16V5M7 9l5-5 5 5M5 20h14"/>',
  purchasing: '<path d="M12 3v10M8 9l4 4 4-4"/><path d="M4 14v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5"/>',
  warehouses: '<path d="M3 10l9-6 9 6v10H3z"/><path d="M8 20v-6h8v6"/><path d="M8 14h8"/>',
  inventory: '<path d="M21 8l-9-5-9 5 9 5 9-5z"/><path d="M3 8v8l9 5 9-5V8"/><path d="M12 13v8"/>',
  invoices: '<path d="M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7l-4-4z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
  accounts: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.8c2 .7 3.2 2.4 3.5 5.2"/>',
  pricing: '<path d="M3 12l9-9h7a2 2 0 0 1 2 2v7l-9 9-9-9z"/><circle cx="15.5" cy="8.5" r="1.3"/>',
  costing: '<rect x="3" y="8" width="18" height="9" rx="1.5"/><path d="M7 8v9M12 8v9M17 8v9M5 17v2M19 17v2"/>',
  notifications: '<path d="M6 9a6 6 0 0 1 12 0c0 6 2 7 2 7H4s2-1 2-7"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3.9a7 7 0 0 0-2-1.2L14.2 3h-4l-.4 2.6a7 7 0 0 0-2 1.2l-2.3-.9-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.3-.9a7 7 0 0 0 2 1.2l.4 2.6h4l.4-2.6a7 7 0 0 0 2-1.2l2.3.9 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  logout: '<path d="M15 4h3a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-3M10 8l-4 4 4 4M6 12h10"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c.8-4 4-6 8-6s7.2 2 8 6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  print: '<path d="M7 9V4h10v5M7 17H5a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-2"/><rect x="7" y="14" width="10" height="6" rx="1"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  eyeoff: '<path d="M3 3l18 18M10.6 5.2A9.6 9.6 0 0 1 12 5c5 0 8.5 4.5 9.5 7a13 13 0 0 1-3 4M6.5 6.8C4.4 8.3 3 10.5 2.5 12c1 2.5 4.5 7 9.5 7 1.3 0 2.5-.3 3.600-.8M9.900 9.900a3 3 0 0 0 4.200 4.200"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/>',
  edit: '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4z"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.5-3M4 4v4h4M4 13a8 8 0 0 0 14.5 3M20 20v-4h-4"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.700 0l3-3a4 4 0 0 0-5.700-5.700l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3a4 4 0 0 0 5.700 5.700l1-1"/>',
};
export function svg(name) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = ICONS[name] || '';
  return s;
}
export const btn = (label, opts = {}) => h('button', { class: 'btn ' + (opts.kind || '') + (opts.small ? ' sm' : ''), type: opts.type || 'button', onclick: opts.onclick, disabled: opts.disabled, title: opts.title, 'aria-label': opts.aria || (label ? null : opts.title) },
  opts.icon ? svg(opts.icon) : null, label);

// one button that opens a short list of related actions: [{ label, icon, href | onclick, danger }]
export function menuBtn(label, icon, items) {
  items = items.filter(Boolean);
  if (!items.length) return null;
  return btn(label, { icon, onclick: () => modal({ title: label, body: h('div', { class: 'stack actions' }, items.map(i => i.href
    ? h('a', { class: 'btn', href: i.href, target: '_blank', onclick: closeTop }, svg(i.icon), i.label)
    : btn(i.label, { icon: i.icon, kind: i.danger ? 'danger' : '', onclick: () => { closeTop(); i.onclick(); } }))) }) });
}
const closeTop = () => { const m = [...document.querySelectorAll('.modal-bg')].pop(); if (m) m.querySelector('header button').click(); };

// sale units, the usual ones first (same list as SALE_UNITS on the server)
export const UNITS = ['carton', 'sack', 'box', 'piece', 'kg', 'pack', 'dozen', 'bundle', 'tray', 'bottle', 'jar', 'tin', 'litre', 'pallet', 'half_kg', 'quarter_kg', 'g100'];

// ---- formatting ----
export const money = p => '£' + ((p || 0) / 100).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
// a typed number: Arabic or Latin digits, "1,200" = twelve hundred, "5,5" = five and a half; NaN when it is not a number
export function num(s) {
  let x = String(s ?? '').replace(/[٠-٩]/g, d => d.charCodeAt(0) - 0x660).replace(/[۰-۹]/g, d => d.charCodeAt(0) - 0x6f0).replace(/٫/g, '.').replace(/٬/g, ',').replace(/،/g, ',').replace(/[£$€\s\u200e\u200f]/g, '');
  x = /^-?[1-9]\d{0,2}(,\d{3})+(\.\d*)?$/.test(x) ? x.replace(/,/g, '') : x.replace(',', '.');
  return /^-?(\d+\.?\d*|\.\d+)$/.test(x) ? parseFloat(x) : NaN;
}
export const poundsToPence = s => Math.round(num(s) * 100);
export const penceToPounds = p => (p / 100).toFixed(2);
const loc = () => getLang() === 'ar' ? 'ar-GB-u-nu-latn' : 'en-GB';
export const fmtDate = iso => iso ? new Date(iso.length === 10 ? iso + 'T12:00:00' : iso).toLocaleDateString(loc(), { day: '2-digit', month: 'short', year: 'numeric' }) : '—';
export const fmtDateTime = iso => iso ? new Date(iso).toLocaleString(loc(), { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—';
export function ago(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return t('time.now');
  if (s < 3600) return t('time.ago', { v: Math.floor(s / 60) + t('time.m') });
  if (s < 86400) return t('time.ago', { v: Math.floor(s / 3600) + t('time.h') });
  return t('time.ago', { v: Math.floor(s / 86400) + t('time.d') });
}
export function countdown(iso) {
  if (!iso) return { text: '—', soon: false, over: false };
  const ms = new Date(iso).getTime() - Date.now();
  if (ms <= 0) return { text: t('time.expired'), soon: true, over: true };
  const m = Math.floor(ms / 60000), d = Math.floor(m / 1440), hh = Math.floor((m % 1440) / 60);
  const text = d ? `${d}${t('time.d')} ${hh}${t('time.h')}` : hh ? `${hh}${t('time.h')} ${m % 60}${t('time.m')}` : `${m}${t('time.m')}`;
  return { text, soon: ms < 48 * 3600e3, over: false };
}

// ---- badges ----
const TONE = {
  order: { active: 'ok', backordered: 'warn', converted: 'info', expired: 'bad', cancelled: '' },
  backorder: { queued: 'warn', partially_allocated: 'info', allocated: 'ok', cancelled: '' },
  invoice: { issued: 'info', partially_paid: 'warn', paid: 'ok', overdue: 'bad', void: '', draft: '' },
  account: { active: 'ok', pending_approval: 'warn', suspended: 'bad' },
  avail: { in_stock: 'ok', low: 'warn', on_request: 'info' },
};
export const badge = (kind, status) => h('span', { class: 'badge ' + (TONE[kind][status] || '') }, t(`${kind}.${status}`));
export const pill = (text, tone = '') => h('span', { class: 'badge ' + tone }, text);

export const customerLabel = o => o.customer_business || o.customer_name || '';

// ---- toast / modal ----
export function toast(msg, kind = '', action) {              // action: {label, onclick}
  let box = document.getElementById('toasts');
  if (!box) { box = h('div', { id: 'toasts' }); document.body.append(box); }
  const el = h('div', { class: 'toast ' + kind + (action ? ' act' : ''), role: 'status' }, msg, action ? h('button', { type: 'button', onclick: () => { el.remove(); action.onclick(); } }, action.label) : null);
  box.append(el);
  setTimeout(() => el.remove(), action ? 6000 : 3800);
}
let modalSeq = 0;
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
export function modal({ title, body, footer, wide, onClose }) {
  const opener = document.activeElement;
  const bg = h('div', { class: 'modal-bg' });
  const titleId = 'mt' + (++modalSeq);
  const close = () => { bg.remove(); document.removeEventListener('keydown', onKey); onClose && onClose(); if (opener && opener.isConnected && opener.focus) opener.focus(); };
  const onKey = e => {
    const stack = document.querySelectorAll('.modal-bg');
    if (stack[stack.length - 1] !== bg) return;
    if (e.key === 'Escape') { close(); return; }
    if (e.key !== 'Tab') return;
    const items = [...m.querySelectorAll(FOCUSABLE)].filter(x => x.offsetParent !== null);
    if (!items.length) { e.preventDefault(); return; }
    const first = items[0], last = items[items.length - 1];
    if (!m.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  document.addEventListener('keydown', onKey);
  const m = h('div', { class: 'modal' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId, tabindex: -1 },
    h('header', {}, h('h2', { id: titleId }, title), h('button', { class: 'iconbtn', type: 'button', onclick: close, 'aria-label': t('common.close') }, svg('x'))),
    h('div', { class: 'mb' }, body),
    footer ? h('footer', {}, typeof footer === 'function' ? footer(close) : footer) : null);
  bg.append(m);
  bg.addEventListener('mousedown', e => { if (e.target === bg) close(); });
  document.body.append(bg);
  const first = m.querySelector('.mb input:not([type=hidden]),.mb select,.mb textarea');
  (first || m.querySelector('footer button.primary,footer button') || m).focus();
  return { close, el: m };
}
export function confirmBox(message, { danger = false, okLabel } = {}) {
  return new Promise(res => {
    let done = false;
    const finish = v => { if (!done) { done = true; res(v); } };
    modal({
      title: t('common.confirm'), body: h('p', {}, message), onClose: () => finish(false),
      footer: close => [btn(t('common.cancel'), { onclick: () => { finish(false); close(); } }),
        btn(okLabel || t('common.ok'), { kind: danger ? 'danger' : 'primary', onclick: () => { finish(true); close(); } })],
    });
  });
}
export const spinner = () => h('div', { class: 'spinner' });
export const empty = (icon, text) => h('div', { class: 'empty' }, h('div', { class: 'big' }, icon), text);

// responsive table: columns = [{label, render(row), cls, align}]
export function table(columns, rows, { onRow, rowClass } = {}) {
  const head = h('tr', {}, columns.map(c => h('th', { class: c.align === 'end' ? 'r' : '' }, c.label)));
  const line = r => h('tr', { class: (onRow ? 'click ' : '') + (rowClass ? rowClass(r) : ''), onclick: onRow ? (e => { if (!e.target.closest('button,a,input,select,label')) onRow(r); }) : null },
    columns.map(c => {
      const td = h('td', { 'data-label': c.label, class: (c.align === 'end' ? 'r ' : '') + (c.cls || '') + (c.label ? '' : ' nolabel') }, c.render(r));
      if (!td.firstElementChild && ['', '—'].includes(td.textContent.trim())) td.classList.add('none');        // nothing to say: phones leave it out
      return td;
    }));
  // a phone draws a long list in steps, so the page does not become hundreds of screens long
  const step = 30, body = h('tbody', {}), phone = matchMedia('(max-width:720px)').matches;
  let shown = 0;
  const more = btn('', { onclick: () => add() });
  const add = () => {
    const next = rows.slice(shown, phone ? shown + step : undefined);
    body.append(...next.map(line)); shown += next.length;
    more.textContent = t('common.showMore', { n: rows.length - shown }); more.hidden = shown >= rows.length;
  };
  add();
  return h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl cards' }, h('thead', {}, head), body), h('div', { class: 'tblmore', hidden: shown >= rows.length, onclick: e => { if (more.hidden) e.currentTarget.hidden = true; } }, more));
}

// ---- product pictures: one source for every screen (photos live in /media/products/<SKU>.webp) ----
const IMG = new Map();
export function setProductImages(list) { for (const p of list || []) if (p && p.sku && p.image) IMG.set(p.sku, p.image); }
export const productImage = sku => IMG.get(sku) || (sku ? '/media/products/' + encodeURIComponent(sku) + '.webp' : '');
export function pthumb(sku, size = '') {
  const box = h('span', { class: 'pth ' + size, 'aria-hidden': 'true' });
  const src = productImage(sku);
  if (!src) { box.textContent = '📦'; return box; }
  const img = h('img', { src, alt: '', loading: 'lazy', decoding: 'async' });
  img.addEventListener('error', () => { img.remove(); box.textContent = '📦'; });
  box.append(img);
  return box;
}
// picture + name (+ small second line) as one table cell
export function prodCell(sku, name, sub, { size = '', bold = true } = {}) {
  return h('div', { class: 'pc' }, pthumb(sku, size),
    h('div', { class: 'pct', dir: 'ltr' }, bold ? h('b', {}, name) : h('span', {}, name), sub ? h('div', { class: 'muted small' }, sub) : null));
}

// overlapping row of up to `max` product pictures from a comma-separated SKU list
export function pstack(skus, total, max = 4) {
  const list = (Array.isArray(skus) ? skus : String(skus || '').split(',')).filter(Boolean).slice(0, max);
  if (!list.length) return h('span', { class: 'muted' }, '—');
  return h('span', { class: 'pstack' }, list.map(s => pthumb(s, 'sm')), total && total > list.length ? h('span', { class: 'more' }, '+' + (total - list.length)) : null);
}

// wraps a <datalist> product input with a live picture of the chosen product ("SKU — name" value)
export function withPreview(input) {
  const box = h('span', { class: 'pth', 'aria-hidden': 'true' }, '📦');
  const upd = () => {
    const sku = String(input.value || '').split(' — ')[0].trim();
    clear(box);
    if (!sku || !String(input.value).includes(' — ')) { box.append('📦'); box.classList.add('empty'); return; }
    box.classList.remove('empty');
    const img = h('img', { src: productImage(sku), alt: '' });
    img.addEventListener('error', () => { img.replaceWith(document.createTextNode('📦')); });
    box.append(img);
  };
  input.addEventListener('input', upd); input.addEventListener('change', upd);
  box.classList.add('empty'); upd();
  return h('div', { class: 'pick' }, box, input);
}

export const CAT_EMOJI = {
  'energy-drinks': '⚡', 'fruit-juice': '🧃', 'soft-drinks': '🥤', ghee: '🧈', tea: '🍵', beans: '🫘', biscuits: '🍪',
  'cheese-spread': '🧀', 'sauces-pickles': '🌶️', spices: '🌿', dates: '🌴', 'cooking-oil': '🫒', snacks: '🍿', rice: '🍚',
  haradh: '🍲', handicraft: '🧺', 'air-freshener': '🌸', incense: '🪔', 'perfumed-water': '💧', perfume: '🧴',
  'solid-perfume': '✨', 'hair-oil': '💆', 'massage-rub': '🫙',
};
export const catName = p => getLang() === 'ar' ? (p.category_ar || p.category_en) : p.category_en;
