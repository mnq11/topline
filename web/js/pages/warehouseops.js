// Warehouse operations: pick lists with barcode scanning, exceptions, stocktakes, replenishment and labels.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, fmtDateTime, empty, clear, spinner, money, svg, prodCell, pthumb } from '../ui.js';
import { formModal } from '../forms.js';

const TABS = ['picking', 'exceptions', 'stocktake', 'replen', 'labels'];
const KINDS = ['wrong_item', 'short_pick', 'damaged', 'count_variance', 'other'];
const PICK_TONE = { open: '', picking: 'warn', picked: 'ok', packed: 'ok', cancelled: '' };
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));
const scanIcon = () => { const i = svg('scan'); i.setAttribute('width', '22'); i.setAttribute('height', '22'); i.setAttribute('fill', 'none'); i.setAttribute('stroke', 'currentColor'); i.setAttribute('stroke-width', '2'); i.style.flex = 'none'; i.style.alignSelf = 'center'; return i; };
const kv = (k, v) => h('div', {}, h('div', { class: 'muted' }, k), h('div', {}, v));

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.warehouseops'));
  const role = ctx.S.user.role, canWork = ['admin', 'warehouse'].includes(role), canMoney = ['admin', 'accountant'].includes(role);
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'picking', excFilter: 'open', days: 30, cover: 21, missing: '' };
  const top = h('div', {}), tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, tabs, body));
  const act = async (fn, msg) => { try { const r = await fn(); if (msg) toast(msg, 'ok'); return r === undefined ? true : r; } catch (e) { toast(errMsg(e), 'bad'); return false; } };
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    const [s, m] = await Promise.all([api.get('/warehouse/summary'), api.get('/warehouse/metrics?days=30')]);
    clear(top).append(h('div', { class: 'grid g3' },
      tile(t('wo.toPick'), s.pick_open + s.pick_picking, s.invoices_unpicked ? 'warn' : ''),
      tile(t('wo.toPack'), s.pick_to_pack, s.pick_to_pack ? 'warn' : ''),
      tile(t('wo.accuracy'), m.accuracy_pct == null ? '—' : m.accuracy_pct + '%', m.accuracy_pct != null && m.accuracy_pct < 98 ? 'warn' : 'ok')));
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } },
      t('wo.tab_' + k), k === 'exceptions' && s.exceptions_open ? h('span', { class: 'badge' }, s.exceptions_open) : null)));
    clear(body).append(spinner());
    try { await ({ picking, exceptions, stocktake, replen, labels })[st.tab](s, m); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  // ------------------------------------------------------------ picking
  async function picking(s, m) {
    const list = (await api.get('/warehouse/pick-lists?active=1')).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('div', { class: 'muted small' }, t('wo.metricLine', { n: m.lists, a: m.accuracy_pct == null ? '—' : m.accuracy_pct + '%', min: m.avg_minutes == null ? '—' : m.avg_minutes, c: m.cost_per_line_p == null ? '—' : money(m.cost_per_line_p) })),
        canWork ? btn(t('wo.newPick'), { kind: 'primary', onclick: newPick }) : null),
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('ord.code'), render: l => h('b', {}, l.code) },
        { label: t('stmt.t_invoice'), render: l => l.invoice_code },
        { label: t('ord.customer'), render: l => l.business_name || l.customer_name },
        { label: t('common.status'), render: l => pill(t('wo.st_' + l.status), PICK_TONE[l.status]) },
        { label: t('wo.lines'), render: l => `${l.lines_done}/${l.lines}`, align: 'end', cls: 'num' },
        { label: t('wo.picker'), render: l => l.picker_name || '—' },
      ], list, { onRow: l => pickModal(l.id) }) : empty('📦', t('wo.noPicks')))));
  }

  async function newPick() {
    const inv = (await api.get('/warehouse/unpicked')).items;
    if (!inv.length) return toast(t('wo.nothingToPick'));
    formModal({ title: t('wo.newPick'), fields: [{ key: 'invoice_id', label: t('stmt.t_invoice'), type: 'select', required: true, span: true,
      options: inv.map(i => ({ value: i.id, label: `${i.code} · ${i.business_name || i.customer_name} · ${money(i.total_p)}` })) }],
    onSave: async d => { if (!d.invoice_id) throw new Error(t('err.invalid_id')); const pl = await api.post('/warehouse/pick-lists', { invoice_id: Number(d.invoice_id) }); toast(t('common.saved'), 'ok'); st.tab = 'picking'; await draw(); pickModal(pl.id); } });
  }

  async function pickModal(id) {
    const box = h('div', { class: 'stack' });
    modal({ title: t('wo.pickList'), wide: true, body: box, onClose: draw });
    async function render(pl) {
      pl = pl || await api.get('/warehouse/pick-lists/' + id);
      const editable = canWork && ['open', 'picking'].includes(pl.status);
      const scan = h('input', { type: 'text', dir: 'ltr', placeholder: t('wo.scanHint'), autocomplete: 'off', style: { flex: '1' } });
      const doScan = async () => {
        const code = scan.value.trim(); if (!code) return; scan.value = '';
        try { render(await api.post(`/warehouse/pick-lists/${id}/scan`, { code, qty: 1 })); } catch (e) { toast(errMsg(e) + (e.extra?.exception ? ' · ' + e.body.error.exception : ''), 'bad'); scan.focus(); }
      };
      scan.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); doScan(); } });
      const reasons = {};
      const rowEl = it => {
        const done = it.picked_qty >= it.qty;
        const reason = h('input', { type: 'text', placeholder: t('wo.shortReason'), value: it.short_reason || '', style: { minWidth: '9rem' }, onchange: async e => { await act(async () => { render(await api.put(`/warehouse/pick-lists/${id}/items/${it.id}`, { picked_qty: it.picked_qty, short_reason: e.target.value })); }); } });
        reasons[it.id] = reason;
        return h('tr', {},
          h('td', { 'data-label': t('wo.location') }, h('b', {}, it.pick_location || '—')),
          h('td', { 'data-label': t('inv.product') }, prodCell(it.sku, it.name, it.sku + (it.barcode ? ' · ' + it.barcode : ''), { size: 'lg' })),
          h('td', { 'data-label': t('bt.batch') }, (it.batches || []).filter(b => b.batch_no).map(b => h('div', { class: 'small' }, `${b.batch_no}${b.expiry_date ? ' · ' + fmtDate(b.expiry_date) : ''} ×${b.qty}`))),
          h('td', { 'data-label': t('wo.need'), class: 'num r' }, it.qty),
          h('td', { 'data-label': t('wo.picked'), class: 'r' }, editable ? h('div', { class: 'row', style: { justifyContent: 'flex-end', gap: '.35rem' } },
            btn('−', { small: true, onclick: () => act(async () => render(await api.put(`/warehouse/pick-lists/${id}/items/${it.id}`, { picked_qty: Math.max(it.picked_qty - 1, 0) }))) }),
            h('b', { class: 'num', style: { minWidth: '2ch', textAlign: 'center', color: done ? 'var(--ok)' : '' } }, it.picked_qty),
            btn('+', { small: true, onclick: () => act(async () => render(await api.put(`/warehouse/pick-lists/${id}/items/${it.id}`, { picked_qty: Math.min(it.picked_qty + 1, it.qty) }))) }),
            btn(t('wo.all'), { small: true, onclick: () => act(async () => render(await api.put(`/warehouse/pick-lists/${id}/items/${it.id}`, { picked_qty: it.qty }))) })) : h('b', { class: 'num' }, it.picked_qty)),
          h('td', { 'data-label': t('wo.shortReason') }, editable && !done ? reason : (it.short_reason || '')));
      };
      const table_ = h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl cards' },
        h('thead', {}, h('tr', {}, ['wo.location', 'inv.product', 'bt.batch', 'wo.need', 'wo.picked', 'wo.shortReason'].map((k, i) => h('th', { class: i > 2 && i < 5 ? 'r' : '' }, t(k))))),
        h('tbody', {}, pl.items.map(rowEl))));
      clear(box).append(
        h('div', { class: 'chips' }, pill(t('wo.st_' + pl.status), PICK_TONE[pl.status]), pill(`${pl.lines_done}/${pl.lines} ${t('wo.lines')}`), pill(`${pl.units_picked}/${pl.units} ${t('wo.units')}`)),
        h('div', { class: 'grid g3 small' }, kv(t('ord.code'), pl.code), kv(t('stmt.t_invoice'), pl.invoice_code), kv(t('ord.customer'), pl.business_name || pl.customer_name)),
        editable ? h('div', { class: 'row' }, h('div', { style: { display: 'flex', gap: '.5rem', flex: '1' } }, scanIcon(), scan)) : null,
        table_,
        h('div', { class: 'row', style: { justifyContent: 'flex-end', flexWrap: 'wrap' } },
          canWork && pl.status === 'open' ? btn(t('wo.start'), { kind: 'primary', onclick: () => act(async () => render(await api.post(`/warehouse/pick-lists/${id}/start`, {}))) }) : null,
          editable ? btn(t('wo.complete'), { kind: 'primary', onclick: () => act(async () => render(await api.post(`/warehouse/pick-lists/${id}/complete`, {})), t('common.saved')) }) : null,
          canWork && pl.status === 'picked' ? btn(t('wo.pack'), { kind: 'primary', onclick: () => act(async () => render(await api.post(`/warehouse/pick-lists/${id}/pack`, {})), t('common.saved')) }) : null,
          editable ? btn(t('mt.cancel'), { kind: 'danger', onclick: async () => { if (await confirmBox(t('wo.cancelAsk'), { danger: true })) { if (await act(() => api.post(`/warehouse/pick-lists/${id}/cancel`, {}))) closeModals(); } } }) : null,
          btn(t('common.close'), { onclick: closeModals })));
      if (editable) scan.focus();
    }
    await render();
  }

  // ------------------------------------------------------------ exceptions
  async function exceptions() {
    const list = (await api.get('/warehouse/exceptions' + (st.excFilter === 'all' ? '' : '?status=' + st.excFilter))).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('div', { class: 'chips' }, ['open', 'resolved', 'all'].map(f => h('button', { class: 'chip ' + (st.excFilter === f ? 'on' : ''), onclick: () => { st.excFilter = f; draw(); } }, t('wo.f_' + f)))),
        canWork ? btn(t('wo.reportExc'), { kind: 'primary', onclick: excForm }) : null),
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('ord.code'), render: e => h('b', {}, e.code) },
        { label: t('fl.kind'), render: e => pill(t('wo.k_' + e.kind), e.kind === 'damaged' || e.kind === 'wrong_item' ? 'warn' : '') },
        { label: t('inv.product'), render: e => e.product_name ? prodCell(e.sku, e.product_name, e.sku, { size: 'sm', bold: false }) : '—' },
        { label: t('wo.qty'), render: e => e.qty ?? '—', align: 'end', cls: 'num' },
        { label: t('ord.note'), render: e => e.note || '—' },
        { label: t('common.status'), render: e => pill(t('wo.f_' + e.status), e.status === 'open' ? 'warn' : 'ok') },
        { label: t('common.date'), render: e => fmtDateTime(e.created_at) },
      ], list, { onRow: e => e.status === 'open' && canWork ? resolveForm(e) : null }) : empty('✅', t('wo.noExc')))));
  }
  function excForm() {
    formModal({ title: t('wo.reportExc'), fields: [
      { key: 'kind', label: t('fl.kind'), type: 'select', options: KINDS.map(k => ({ value: k, label: t('wo.k_' + k) })), value: 'damaged', required: true },
      { key: 'code', label: t('wo.skuOrBarcode'), hint: t('wo.skuHint') }, { key: 'qty', label: t('wo.qty'), type: 'number' },
      { key: 'note', label: t('ord.note'), type: 'textarea', span: true }],
    onSave: async d => {
      const body = { kind: d.kind, qty: d.qty, note: d.note };
      if (d.code) body.product_id = (await api.get('/warehouse/scan?code=' + encodeURIComponent(d.code))).product.id;
      await api.post('/warehouse/exceptions', body); toast(t('common.saved'), 'ok'); st.tab = 'exceptions'; draw();
    } });
  }
  function resolveForm(e) {
    const canWriteOff = e.kind === 'damaged' && e.sku && e.qty;
    formModal({ title: `${e.code} · ${t('wo.resolve')}`, intro: e.note || '', fields: [
      { key: 'resolution', label: t('wo.resolution'), type: 'textarea', span: true, required: true },
      ...(canWriteOff ? [{ key: 'write_off', label: t('wo.writeOff', { n: e.qty }), type: 'checkbox', span: true }] : [])],
    onSave: async d => { await api.post(`/warehouse/exceptions/${e.id}/resolve`, d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  // ------------------------------------------------------------ stocktake
  async function stocktake() {
    const list = (await api.get('/warehouse/stocktakes')).items;
    clear(body).append(h('div', { class: 'stack' },
      canWork ? h('div', { class: 'row' }, btn(t('wo.newCount'), { kind: 'primary', onclick: newCount })) : null,
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('ord.code'), render: s => h('b', {}, s.code) }, { label: t('wh.title'), render: s => s.warehouse_name },
        { label: t('common.status'), render: s => pill(t('wo.cs_' + s.status), s.status === 'open' ? 'warn' : s.status === 'posted' ? 'ok' : '') },
        { label: t('wo.counted'), render: s => `${s.counted}/${s.lines}`, align: 'end', cls: 'num' }, { label: t('common.date'), render: s => fmtDateTime(s.created_at) },
      ], list, { onRow: s => countModal(s.id) }) : empty('🧮', t('wo.noCounts')))));
  }
  async function newCount() {
    const whs = await api.get('/warehouses');
    formModal({ title: t('wo.newCount'), intro: t('wo.countIntro'), fields: [{ key: 'warehouse_id', label: t('wh.title'), type: 'select', options: whs.map(w => ({ value: w.id, label: w.name })), value: (whs.find(w => w.is_default) || whs[0] || {}).id }, { key: 'note', label: t('ord.note') }],
      onSave: async d => { const s = await api.post('/warehouse/stocktakes', d); toast(t('common.saved'), 'ok'); st.tab = 'stocktake'; await draw(); countModal(s.id); } });
  }
  async function countModal(id) {
    const box = h('div', { class: 'stack' });
    modal({ title: t('wo.stocktake'), wide: true, body: box, onClose: draw });
    async function render(s) {
      s = s || await api.get('/warehouse/stocktakes/' + id);
      const open = canWork && s.status === 'open';
      const scan = h('input', { type: 'text', dir: 'ltr', placeholder: t('wo.countScan'), autocomplete: 'off', style: { flex: '1' } });
      scan.addEventListener('keydown', async e => { if (e.key !== 'Enter') return; e.preventDefault(); const code = scan.value.trim(); if (!code) return; scan.value = ''; try { render(await api.post(`/warehouse/stocktakes/${id}/count`, { code, qty: 1 })); } catch (er) { toast(errMsg(er), 'bad'); } });
      const cols = [
        { label: t('wo.location'), render: l => l.pick_location || '—' },
        { label: t('inv.product'), render: l => prodCell(l.sku, l.name, l.sku, { size: 'sm', bold: false }) },
        { label: t('wo.system'), render: l => l.system_qty, align: 'end', cls: 'num' },
        { label: t('wo.counted'), align: 'end', render: l => open ? h('input', { type: 'number', min: '0', dir: 'ltr', value: l.counted_qty ?? '', style: { width: '6rem' }, onchange: e => act(async () => render(await api.put(`/warehouse/stocktakes/${id}/lines/${l.id}`, { counted_qty: e.target.value === '' ? null : Number(e.target.value) }))) }) : (l.counted_qty ?? '—') },
        { label: t('wo.variance'), align: 'end', cls: 'num', render: l => l.variance == null ? '—' : h('b', { style: { color: l.variance < 0 ? 'var(--bad)' : l.variance > 0 ? 'var(--ok)' : '' } }, (l.variance > 0 ? '+' : '') + l.variance + (l.apply_error ? ' ⚠' : '')) },
      ];
      clear(box).append(
        h('div', { class: 'chips' }, pill(t('wo.cs_' + s.status), s.status === 'open' ? 'warn' : s.status === 'posted' ? 'ok' : ''), pill(`${s.counted}/${s.lines.length} ${t('wo.counted')}`), pill(`${s.warehouse_name}`), canMoney ? pill(t('wo.varianceValue') + ' ' + money(s.variance_value_p), s.variance_value_p < 0 ? 'bad' : '') : null),
        open ? h('div', { class: 'row' }, h('div', { style: { display: 'flex', gap: '.5rem', flex: '1' } }, scanIcon(), scan)) : null,
        h('div', { class: 'card flush' }, table(cols, s.lines)),
        h('div', { class: 'row', style: { justifyContent: 'flex-end', flexWrap: 'wrap' } },
          open ? btn(t('wo.postCount'), { kind: 'primary', onclick: async () => { if (!(await confirmBox(t('wo.postAsk', { n: s.variance_lines }), {}))) return; try { render(await api.post(`/warehouse/stocktakes/${id}/post`, {})); toast(t('common.saved'), 'ok'); } catch (e) { toast(errMsg(e) + (e.extra?.lines ? ': ' + e.body.error.lines.map(x => x.sku).join(', ') : ''), 'bad'); render(); } } }) : null,
          open ? btn(t('mt.cancel'), { kind: 'danger', onclick: async () => { if (await confirmBox(t('wo.cancelAsk'), { danger: true })) { if (await act(() => api.post(`/warehouse/stocktakes/${id}/cancel`, {}))) closeModals(); } } }) : null,
          btn(t('common.close'), { onclick: closeModals })));
      if (open) scan.focus();
    }
    await render();
  }

  // ------------------------------------------------------------ replenishment
  async function replen() {
    const q = `days=${st.days}&cover=${st.cover}`;
    const list = (await api.get('/warehouse/replenishment?' + q)).items;
    const sel = (key, vals, label) => h('label', { class: 'f', style: { margin: 0 } }, label, h('select', { onchange: e => { st[key] = Number(e.target.value); draw(); } }, vals.map(v => h('option', { value: v, selected: st[key] === v }, v))));
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('div', { class: 'row' }, sel('days', [14, 30, 60, 90], t('wo.salesDays')), sel('cover', [7, 14, 21, 30, 45], t('wo.coverDays'))),
        h('a', { class: 'btn', href: '/api/v1/warehouse/replenishment?format=csv&' + q, download: '' }, svg('download'), t('common.export'))),
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('inv.product'), render: r => prodCell(r.sku, r.name, r.sku) },
        { label: t('wo.available'), render: r => r.available, align: 'end', cls: 'num' }, { label: t('wo.minLevel'), render: r => r.min_level, align: 'end', cls: 'num' },
        { label: t('wo.perDay'), render: r => r.per_day, align: 'end', cls: 'num' },
        { label: t('wo.cover'), render: r => r.days_cover == null ? '—' : pill(r.days_cover + ' ' + t('wo.daysShort'), r.days_cover < 7 ? 'bad' : r.days_cover < 14 ? 'warn' : ''), align: 'end' },
        { label: t('wo.onOrder'), render: r => r.on_order || '—', align: 'end', cls: 'num' },
        { label: t('wo.suggested'), render: r => h('b', {}, r.suggested), align: 'end', cls: 'num' },
        ...(canMoney ? [{ label: t('wo.estCost'), render: r => money(r.est_cost_p), align: 'end', cls: 'num' }] : []),
      ], list) : empty('✅', t('wo.noReplen')))));
  }

  // ------------------------------------------------------------ labels and scan lookup
  async function labels(s) {
    const list = (await api.get('/warehouse/labels' + (st.missing === '1' ? '?missing=1' : st.missing === 'carton' ? '?missing=carton' : ''))).items;
    st.sel = st.sel || new Set();
    const out = h('div', {});
    const code = h('input', { type: 'text', dir: 'ltr', placeholder: t('wo.lookupHint'), style: { flex: '1' }, autocomplete: 'off' });
    const lookup = async () => {
      if (!code.value.trim()) return;
      try {
        const r = await api.get('/warehouse/scan?code=' + encodeURIComponent(code.value.trim()));
        if (r.location) {
          clear(out).append(h('div', { class: 'card stack' }, h('h3', { style: { margin: 0 } }, t('wo.rackHas', { loc: r.location })),
            h('div', { class: 'stack' }, r.products.map(p => h('a', { class: 'pc', href: '#/warehouse-ops?tab=labels', onclick: () => { code.value = p.sku; lookup(); } }, prodCell(p.sku, p.name, p.sku, { size: 'sm' }))))));
          return code.select();
        }
        const g = r.gs1, how = { unit: t('wo.asUnit'), carton: t('wo.asCarton'), sku: t('wo.asSku') }[r.scanned_as];
        clear(out).append(h('div', { class: 'card stack' }, h('div', { class: 'row between' }, h('div', { class: 'pc' }, pthumb(r.product.sku, 'xl'), h('div', {}, h('h3', { style: { margin: 0 } }, r.product.name), h('div', { class: 'muted small', dir: 'ltr' }, r.product.sku))), h('div', { class: 'row' }, pill(how, 'info'), pill(r.product.pick_location || t('wo.noLocation')))),
          g ? h('div', { class: 'notice' }, h('b', {}, t('wo.gs1Read') + ': '), [g.gtin ? 'GTIN ' + g.gtin : null, g.batch ? t('bt.batch') + ' ' + g.batch : null, g.expiry ? t('inv.expiry') + ' ' + fmtDate(g.expiry) : null, g.count ? t('wo.qty') + ' ' + g.count : null, g.serial ? 'SN ' + g.serial : null].filter(Boolean).join(' · ')) : null,
          h('div', { class: 'grid g3' }, tile(t('wo.onHand'), r.on_hand), tile(t('wo.available'), r.available, r.available <= 0 ? 'bad' : ''), tile(t('wo.held'), r.held, r.held ? 'warn' : '')),
          r.batches.length ? h('div', { class: 'card flush' }, table([{ label: t('bt.batch'), render: b => b.batch_no }, { label: t('inv.expiry'), render: b => b.expiry_date ? fmtDate(b.expiry_date) : '—' }, { label: t('wo.qty'), render: b => b.qty_remaining, align: 'end', cls: 'num' },
            { label: '', render: b => b.quarantined ? pill(t('qa.quarantined'), 'bad') : '' }], r.batches)) : null));
      } catch (e) { clear(out).append(h('div', { class: 'notice warn' }, errMsg(e))); }
      code.select();
    };
    code.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); lookup(); } });
    const bar = (v, kind, ok) => !v ? pill(t('wo.none'), 'warn') : h('div', { class: 'bcell' },
      h('img', { src: '/api/v1/barcode/svg?text=0&code=' + encodeURIComponent(v), alt: '', loading: 'lazy', height: 30 }),
      h('div', {}, h('span', { dir: 'ltr' }, v), ' ', ok ? pill({ ean13: 'EAN-13', ean8: 'EAN-8', upca: 'UPC-A', itf14: 'ITF-14', code128: 'Code 128' }[kind] || '', '') : pill(t('wo.badCheck'), 'bad')));
    const pick = p => h('input', { type: 'checkbox', checked: st.sel.has(p.id), 'aria-label': t('wo.selectRow', { sku: p.sku }), onclick: e => e.stopPropagation(),
      onchange: e => { e.target.checked ? st.sel.add(p.id) : st.sel.delete(p.id); counter.textContent = t('wo.selected', { n: st.sel.size }); } });
    const counter = h('span', { class: 'muted small' }, t('wo.selected', { n: st.sel.size }));
    const filt = h('select', { 'aria-label': t('wo.filter'), onchange: e => { st.missing = e.target.value; draw(); } },
      [['', t('common.all')], ['1', t('wo.onlyMissing', { n: s.no_barcode })], ['carton', t('wo.onlyMissingCarton')]].map(([v, l]) => h('option', { value: v, selected: (st.missing || '') === v }, l)));
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row' }, h('div', { style: { display: 'flex', gap: '.5rem', flex: '1' } }, scanIcon(), code), btn(t('wo.lookup'), { onclick: lookup })), out,
      h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, t('wo.labels')),
        h('div', { class: 'row' }, filt, counter,
          btn(t('wo.selectAll'), { small: true, onclick: () => { list.forEach(p => st.sel.add(p.id)); draw(); } }),
          btn(t('wo.clearSel'), { small: true, onclick: () => { st.sel.clear(); draw(); } }),
          btn(t('wo.printLabels'), { small: true, kind: 'primary', icon: 'download', onclick: () => printLabels(list) }))),
      h('div', { class: 'card flush' }, table([{ label: '', render: p => pick(p), cls: 'nolabel' }, { label: 'SKU', render: p => p.sku }, { label: t('inv.product'), render: p => prodCell(p.sku, p.name, null, { size: 'sm', bold: false }) },
        { label: t('wo.barcodeUnit'), render: p => bar(p.barcode, p.barcode_kind, p.barcode_ok) }, { label: t('wo.barcodeCarton'), render: p => bar(p.carton_barcode, p.carton_barcode_kind, p.carton_barcode_ok) },
        { label: t('wo.location'), render: p => p.pick_location || '—' }],
      list, { onRow: canWork ? labelForm : null }))));
  }
  function printLabels(list) {
    const ids = [...(st.sel || [])];
    if (!ids.length) return toast(t('wo.pickSome'), 'warn');
    const kind = h('select', {}, ['unit', 'carton', 'location'].map(k => h('option', { value: k }, t('wo.lbl_' + k))));
    const layout = h('select', {}, ['sheet', 'small', 'large'].map(k => h('option', { value: k }, t('wo.lay_' + k))));
    const copies = h('input', { type: 'number', min: 1, max: 20, value: 1, dir: 'ltr' });
    modal({ title: t('wo.printLabels'), body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('wo.selected', { n: ids.length })),
      h('label', { class: 'f' }, t('wo.lblKind'), kind), h('label', { class: 'f' }, t('wo.lblLayout'), layout), h('label', { class: 'f' }, t('wo.copies'), copies), h('div', { class: 'notice' }, t('wo.lblHelp'))),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('wo.printLabels'), { kind: 'primary', onclick: () => {
        window.open(`/api/v1/warehouse/labels/print?ids=${ids.join(',')}&kind=${kind.value}&layout=${layout.value}&copies=${Math.max(1, Math.min(20, +copies.value || 1))}`, '_blank'); close(); } })] });
  }
  function labelForm(p) {
    formModal({ title: `${p.sku} · ${p.name}`, fields: [{ key: 'barcode', label: t('wo.barcodeUnit'), value: p.barcode, hint: t('wo.barcodeHint') }, { key: 'carton_barcode', label: t('wo.barcodeCarton'), value: p.carton_barcode, hint: t('wo.cartonHint') }, { key: 'pick_location', label: t('wo.location'), value: p.pick_location, placeholder: 'A1-03' }],
      onSave: async d => { await api.put('/warehouse/labels/' + p.id, d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  draw();
}
