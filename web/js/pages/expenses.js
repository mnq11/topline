// Expenses: photograph a receipt -> the text is read into fields -> a person checks them -> the administrator approves -> export.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { shrink, readText } from '../ocr.js';
import { h, btn, svg, pill, table, toast, modal, confirmBox, money, poundsToPence, penceToPounds, fmtDate, fmtDateTime, empty, clear, spinner, debounce, num } from '../ui.js';

const TONE = { pending: 'warn', approved: 'ok', rejected: 'bad', void: '' };
const METHODS = ['card', 'bank_transfer', 'cash', 'cheque', 'other'];
const today = () => new Date().toISOString().slice(0, 10);
const orig = (c, cur) => cur === 'GBP' ? money(c) : (c / 100).toLocaleString('en-GB', { minimumFractionDigits: 2 }) + ' ' + cur;

export default async function (view, params, ctx) {
  const isAdmin = ctx.S.user.role === 'admin';
  if (params.id === 'new') return editor(view, null, ctx, isAdmin);
  if (params.id) return detail(view, params.id, ctx, isAdmin);
  ctx.setTitle(t('nav.expenses'));
  const st = { status: params.query.get('status') || '', q: '' };
  const chips = h('div', { class: 'chips' }), body = h('div', { class: 'stack' });

  async function load() {
    clear(chips).append(...['', 'pending', 'approved', 'rejected', 'void'].map(s => h('button', { class: 'chip ' + (st.status === s ? 'on' : ''), onclick: () => { st.status = s; load(); } }, s ? t('ex.st_' + s) : t('common.all'))));
    clear(body).append(spinner());
    const r = await api.get('/expenses?' + new URLSearchParams({ status: st.status, q: st.q })), s = r.summary;
    const tile = (k, v, sub, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v), sub ? h('div', { class: 's' }, sub) : null);
    clear(body).append(
      h('div', { class: 'grid g3' }, tile(t('ex.waiting'), s.pending, money(s.pending_p), s.pending ? 'warn' : ''), tile(t('ex.ready'), s.ready, money(s.ready_p), s.ready ? 'ok' : ''), tile(t('ex.month'), money(s.month_p))),
      h('div', { class: 'card flush' }, r.items.length ? table([
        { label: t('ord.code'), render: e => h('b', {}, e.code, e.file_mime ? ' 📎' : '') }, { label: t('common.date'), render: e => fmtDate(e.expense_date) },
        { label: t('ex.vendor'), render: e => h('span', { dir: 'auto' }, e.vendor) }, { label: t('ex.category'), render: e => t('ex.cat_' + e.category) },
        { label: t('ex.container'), render: e => e.container_code || '—' }, { label: t('ord.by'), render: e => e.created_by || '—' },
        { label: t('ex.total'), render: e => h('b', {}, money(e.total_p)), align: 'end' },
        { label: t('common.status'), render: e => h('span', {}, pill(t('ex.st_' + e.status), TONE[e.status]), e.export_code ? h('div', { class: 'muted tiny' }, t('ex.inFile', { code: e.export_code })) : null) },
      ], r.items, { onRow: e => ctx.nav('expenses/' + e.id) }) : empty('🧾', t('ex.none'))),
      h('div', { class: 'card stack' }, h('div', { class: 'row between' }, h('h2', {}, t('ex.exports')),
        btn(t('ex.exportNow', { n: s.ready }), { kind: 'primary', icon: 'download', disabled: !s.ready, onclick: async () => { try { const x = await api.post('/expenses/export'); toast(t('ex.exported', { code: x.code, n: x.count }), 'ok'); load(); } catch (e) { toast(errMsg(e), 'bad'); } } })),
        h('div', { class: 'muted small' }, t('ex.exportHelp')),
        r.exports.map(x => h('div', { class: 'row between' }, h('span', {}, h('b', {}, x.code), ` · ${fmtDate(x.created_at)} · ${t('ex.nItems', { n: x.n })} · ${money(x.total_p)}`),
          h('span', { class: 'row' }, h('a', { class: 'btn sm', href: `/api/v1/expenses/export/${x.id}?format=xlsx`, download: '' }, svg('download'), 'Excel'), h('a', { class: 'btn sm', href: `/api/v1/expenses/export/${x.id}?format=csv`, download: '' }, svg('download'), 'CSV'))))));
  }
  view.append(h('div', { class: 'stack' }, h('div', { class: 'row' },
    h('div', { class: 'grow', style: { minWidth: '200px' } }, h('input', { type: 'search', placeholder: t('ex.search'), oninput: debounce(e => { st.q = e.target.value; load(); }, 250) })),
    btn(t('ex.new'), { kind: 'primary', icon: 'plus', onclick: () => ctx.nav('expenses/new') })), h('div', { class: 'notice' }, t('ex.help')), chips, body));
  await load();
}

async function detail(view, id, ctx, isAdmin) {
  const e = await api.get('/expenses/' + id);
  ctx.setTitle(e.code);
  if (params_edit(ctx)) return editor(view, e, ctx, isAdmin);
  const act = (fn, msg) => async () => { try { await fn(); toast(msg, 'ok'); ctx.refreshBadge(); ctx.reload(); } catch (x) { toast(errMsg(x), 'bad'); } };
  const kv = (k, v) => [h('dt', {}, k), h('dd', {}, v)];
  const src = `/api/v1/expenses/${e.id}/file`;
  function reject() {
    const why = h('textarea', { rows: 3 });
    modal({ title: t('ex.reject'), body: h('label', { class: 'f' }, t('ex.reason'), why), footer: close => [btn(t('common.cancel'), { onclick: close }),
      btn(t('ex.reject'), { kind: 'danger', onclick: async () => { try { await api.post(`/expenses/${e.id}/reject`, { reason: why.value }); close(); toast(t('ex.st_rejected'), 'ok'); ctx.reload(); } catch (x) { toast(errMsg(x), 'bad'); } } })] });
  }
  view.append(h('div', { class: 'stack' },
    h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav('expenses') }),
      isAdmin && e.status === 'pending' ? btn(t('ex.approve'), { kind: 'primary', icon: 'check', onclick: act(() => api.post(`/expenses/${e.id}/approve`), t('ex.approvedOk')) }) : null,
      isAdmin && e.status === 'pending' ? btn(t('ex.reject'), { kind: 'danger', icon: 'x', onclick: reject }) : null,
      ['pending', 'rejected'].includes(e.status) ? btn(t('common.edit'), { icon: 'edit', onclick: () => ctx.nav(`expenses/${e.id}?edit=1`) }) : null,
      isAdmin && e.status === 'approved' && !e.export_id ? btn(t('ex.void'), { kind: 'danger', onclick: async () => { if (await confirmBox(t('ex.voidConfirm'), { danger: true })) act(() => api.post(`/expenses/${e.id}/void`), t('ex.st_void'))(); } }) : null),
    e.status === 'pending' && !isAdmin ? h('div', { class: 'notice warn' }, t('ex.waitAdmin')) : null,
    e.status === 'rejected' ? h('div', { class: 'notice bad' }, t('ex.reason') + ': ' + e.reject_reason) : null,
    h('div', { class: 'grid g2' },
      h('div', { class: 'card' }, h('div', { class: 'row between' }, h('h2', {}, e.code), pill(t('ex.st_' + e.status), TONE[e.status])),
        h('dl', { class: 'kv' }, kv(t('ex.vendor'), e.vendor), kv(t('ex.invoiceNo'), e.invoice_no || '—'), kv(t('common.date'), fmtDate(e.expense_date)), kv(t('ex.category'), t('ex.cat_' + e.category)),
          kv(t('ex.total'), h('b', {}, orig(e.total_c, e.currency))), e.currency !== 'GBP' ? kv(t('ex.inGbp'), `${money(e.total_p)} (1 ${e.currency} = £${e.fx_rate})`) : null,
          kv(t('ex.vat'), money(e.vat_p)), kv(t('ex.net'), money(e.net_p)), kv(t('ex.paidBy'), t('pay.' + e.pay_method)), e.container_code ? kv(t('ex.container'), e.container_code) : null,
          e.note ? kv(t('ord.note'), e.note) : null, kv(t('ord.by'), `${e.created_by || '—'} · ${fmtDateTime(e.created_at)}`),
          e.decided_by ? kv(t(e.status === 'rejected' ? 'ex.rejectedBy' : 'ex.approvedBy'), `${e.decided_by} · ${fmtDateTime(e.decided_at)}`) : null, e.export_code ? kv(t('ex.exportFile'), e.export_code) : null)),
      h('div', { class: 'card receipt' }, !e.file_mime ? empty('🧾', t('ex.noPhoto')) : e.file_mime === 'application/pdf' ? h('a', { class: 'btn', href: src, target: '_blank' }, svg('invoices'), t('ex.openPdf')) :
        h('a', { href: src, target: '_blank', title: t('pic.zoom') }, h('img', { src, alt: t('ex.photoOf', { code: e.code }) }))))));
}
const params_edit = ctx => ctx.route().query.get('edit') === '1';

async function editor(view, e, ctx, isAdmin) {
  ctx.setTitle(e ? e.code : t('ex.new'));
  const meta = await api.get('/expenses/meta');
  let file = null, seq = 0;
  const f = {
    vendor: h('input', { value: e ? e.vendor : '', dir: 'auto', maxLength: 120 }), invoice_no: h('input', { value: e?.invoice_no || '', dir: 'ltr', maxLength: 60 }),
    expense_date: h('input', { type: 'date', dir: 'ltr', max: today(), value: e ? e.expense_date : today() }),
    category: h('select', {}, meta.categories.map(c => h('option', { value: c }, t('ex.cat_' + c)))),
    currency: h('select', { dir: 'ltr' }, meta.currencies.map(c => h('option', { value: c }, c))),
    total: h('input', { inputmode: 'decimal', dir: 'ltr', value: e ? penceToPounds(e.total_c) : '' }), vat: h('input', { inputmode: 'decimal', dir: 'ltr', value: e && e.vat_c ? penceToPounds(e.vat_c) : '' }),
    fx: h('input', { inputmode: 'decimal', dir: 'ltr', value: e?.fx_rate || '' }),
    pay: h('select', {}, METHODS.map(m => h('option', { value: m }, t('pay.' + m)))),
    container: h('select', {}, h('option', { value: '' }, t('ex.noContainer')), meta.containers.map(c => h('option', { value: c.id }, `${c.code} · ${c.supplier || '—'}` + (c.status === 'received' ? ' · ' + t('co.received') : '')))),
    note: h('input', { value: e?.note || '' }),
  };
  f.category.value = e ? e.category : 'other'; f.currency.value = e ? e.currency : 'GBP'; f.pay.value = e ? e.pay_method : 'card'; f.container.value = e?.container_id || '';
  const fxBox = h('label', { class: 'f' }, h('span', {}, ''), f.fx, h('span', { class: 'hint' }, t('ex.fxHint')));
  const late = h('div', { class: 'notice warn', hidden: true }, t('ex.lateContainer'));
  const calc = h('div', { class: 'muted small num' });
  const sync = async (ask) => {
    const cur = f.currency.value;
    fxBox.hidden = cur === 'GBP'; fxBox.firstChild.textContent = t('ex.rate', { cur });
    if (ask && cur !== 'GBP') { f.fx.value = ''; try { const r = await api.get('/fx/rates'); if (f.currency.value === cur && !f.fx.value) f.fx.value = r.rates[cur] || ''; } catch (x) { toast(errMsg(x), 'bad'); } }
    const c = meta.containers.find(x => String(x.id) === f.container.value); late.hidden = !(c && c.status === 'received');
    const tot = poundsToPence(f.total.value), vat = f.vat.value ? poundsToPence(f.vat.value) : 0, k = cur === 'GBP' ? 1 : num(f.fx.value);
    calc.textContent = tot > 0 && vat >= 0 && k > 0 ? `${t('ex.net')}: ${money(Math.round((tot - vat) * k))} · ${t('ex.vat')}: ${money(Math.round(vat * k))} · ${t('ex.total')}: ${money(Math.round(tot * k))}` : '';
  };
  f.currency.addEventListener('change', () => sync(true));
  for (const k of ['total', 'vat', 'fx', 'container']) f[k].addEventListener(k === 'container' ? 'change' : 'input', () => sync());

  const preview = h('div', { class: 'receipt' }), status = h('div', { 'aria-live': 'polite' });
  const show = src => { clear(preview).append(h('img', { src, alt: t('ex.photo') })); };
  if (e?.file_mime && e.file_mime !== 'application/pdf') show(`/api/v1/expenses/${e.id}/file`); else if (e?.file_mime) preview.append(pill('PDF', 'info')); else preview.append(empty('📷', t('ex.photoHint')));

  async function take(input) {
    const fl = input.files[0]; input.value = '';
    if (!fl) return;
    const my = ++seq;
    if (fl.type === 'application/pdf') {
      if (fl.size > 1400000) return toast(t('err.file_too_large'), 'bad');
      const r = new FileReader(); r.onload = () => { file = r.result; clear(preview).append(pill('PDF: ' + fl.name, 'info')); clear(status).append(h('div', { class: 'notice' }, t('ex.pdfManual'))); }; r.readAsDataURL(fl);
      return;
    }
    let img;
    try { img = await shrink(fl); } catch (x) { return toast(t('err.bad_file'), 'bad'); }
    file = img.url; show(file);
    const bar = h('progress', { max: 1, value: 0.02, 'aria-label': t('ex.reading') });
    clear(status).append(h('div', { class: 'notice' }, t('ex.reading'), ' ', bar));
    try {
      const text = await readText(img.bitmap, p => { if (my === seq) bar.value = p; });
      const r = await api.post('/expenses/parse', { text });
      if (my !== seq || !status.isConnected) return;
      const found = [];
      const put = (el, v, label) => { if (v != null && v !== '') { el.value = v; found.push(label); el.classList.add('filled'); el.addEventListener('input', () => el.classList.remove('filled'), { once: true }); } };
      put(f.vendor, r.vendor, t('ex.vendor')); put(f.invoice_no, r.invoice_no, t('ex.invoiceNo')); put(f.expense_date, r.expense_date, t('common.date'));
      put(f.total, r.total_c != null ? penceToPounds(r.total_c) : null, t('ex.total')); put(f.vat, r.vat_c != null ? penceToPounds(r.vat_c) : null, t('ex.vat'));
      if (r.category !== 'other') put(f.category, r.category, t('ex.category'));
      if (r.currency !== f.currency.value) { f.currency.value = r.currency; await sync(true); } else sync();
      clear(status).append(h('div', { class: 'notice ' + (r.total_c != null ? 'ok' : 'warn') }, found.length ? t('ex.found', { list: found.join(' · ') }) : t('ex.foundNone')));
    } catch (x) { console.error(x); if (my === seq) clear(status).append(h('div', { class: 'notice warn' }, t('ex.readFailed'))); }
  }
  const cam = h('input', { type: 'file', accept: 'image/*', capture: 'environment', hidden: true, 'aria-label': t('ex.camera'), onchange: ev => take(ev.target) });
  cam.setAttribute('capture', 'environment');
  const pick = h('input', { type: 'file', accept: 'image/*,application/pdf', hidden: true, 'aria-label': t('ex.upload'), onchange: ev => take(ev.target) });

  async function save(b) {
    const total = poundsToPence(f.total.value), vat = f.vat.value.trim() ? poundsToPence(f.vat.value) : 0;
    if (!(total > 0) || !(vat >= 0)) return toast(t('err.invalid_amount'), 'bad');
    b.disabled = true;
    const d = { vendor: f.vendor.value, invoice_no: f.invoice_no.value, expense_date: f.expense_date.value, category: f.category.value, currency: f.currency.value, fx_rate: f.fx.value ? String(num(f.fx.value)) : null, total_c: total, vat_c: vat,
      pay_method: f.pay.value, container_id: f.container.value ? +f.container.value : null, note: f.note.value, file: file ? { data: file } : null };
    try { const r = e ? await api.put('/expenses/' + e.id, d) : await api.post('/expenses', d); toast(t('ex.saved'), 'ok'); ctx.refreshBadge(); ctx.nav('expenses/' + r.id); }
    catch (x) { toast(errMsg(x), 'bad'); b.disabled = false; }
  }
  const lab = (k, el, hint) => h('label', { class: 'f' }, k, el, hint ? h('span', { class: 'hint' }, hint) : null);
  view.append(h('div', { class: 'stack' }, h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav(e ? 'expenses/' + e.id : 'expenses') })),
    h('div', { class: 'grid g2' },
      h('div', { class: 'card stack' }, h('h2', {}, t('ex.photo')), h('div', { class: 'row' }, btn(t('ex.camera'), { kind: 'primary', icon: 'scan', onclick: () => cam.click() }), btn(t('ex.upload'), { icon: 'upload', onclick: () => pick.click() }), cam, pick), status, preview),
      h('div', { class: 'card stack' }, h('h2', {}, t('ex.data')), h('div', { class: 'grid g2' }, lab(t('ex.vendor'), f.vendor), lab(t('ex.invoiceNo'), f.invoice_no), lab(t('common.date'), f.expense_date), lab(t('ex.category'), f.category),
        lab(t('ex.total'), f.total, t('ex.totalHint')), lab(t('ex.vat'), f.vat), lab(t('ex.currency'), f.currency), fxBox, lab(t('ex.paidBy'), f.pay), lab(t('ex.container'), f.container, t('ex.containerHint'))),
      late, lab(t('ord.note'), f.note), calc, h('div', { class: 'muted small' }, t('ex.checkIt')), h('div', {}, btn(isAdmin ? t('common.save') : t('ex.submit'), { kind: 'primary', icon: 'check', onclick: ev => save(ev.currentTarget) }))))));
  sync();
}
