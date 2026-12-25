import { t, getLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, debounce, fmtDateTime, fmtDate, empty, clear, spinner, catName, svg, money, poundsToPence, prodCell, withPreview } from '../ui.js';

export default async function (view, params, ctx) {
  const isAdmin = ['admin', 'warehouse'].includes(ctx.S.user.role);      // may receive, adjust and move stock
  ctx.setTitle(t('nav.inventory'));
  const st = { tab: isAdmin && params.query.get('tab') === 'batches' ? 'batches' : 'stock', q: '', filter: params.query.get('filter') || '', bf: params.query.get('bf') || 'active', wh: '' };
  const body = h('div', {}), tabs = h('div', { class: 'tabs' });
  let stock = [], whs = [];

  async function load() {
    [stock, whs] = await Promise.all([api.get('/inventory' + (st.wh ? '?warehouse_id=' + st.wh : '')), api.get('/warehouses')]);
    whs = whs.filter(w => w.active);
    draw();
    if (params.query.get('receive') && isAdmin) { params.query.delete('receive'); history.replaceState(null, '', '#/inventory'); receive(); }
  }

  function drawTabs() {
    clear(tabs).append(...['stock', isAdmin ? 'batches' : null, isAdmin ? 'receipts' : null].filter(Boolean).map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('inv.tab_' + k))));
  }

  const search = h('input', { type: 'search', placeholder: t('cat.search'), oninput: debounce(e => { st.q = e.target.value; draw(); }, 150) });
  const chipsBox = h('div', { class: 'chips' });
  const whSel = h('select', { 'aria-label': t('wh.title'), onchange: e => { st.wh = e.target.value; load(); } });
  const toolbar = h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } }, search), whSel, chipsBox);

  async function draw() {
    drawTabs(); clear(body);
    toolbar.hidden = st.tab !== 'stock';
    clear(whSel).append(h('option', { value: '' }, t('wh.all')), ...whs.map(w => h('option', { value: w.id, selected: String(w.id) === String(st.wh) }, w.name)));
    whSel.hidden = whs.length < 2;
    if (st.tab === 'receipts') return receiptsTab();
    if (st.tab === 'batches') return batchesTab();
    const q = st.q.trim().toLowerCase();
    const free = r => r.available + (r.from_source || 0);        // pieces that can still be taken out of unopened cartons
    const rows = stock.filter(r => r.active && (!q || r.name.toLowerCase().includes(q) || r.sku.toLowerCase().includes(q)) &&
      (!st.filter || (st.filter === 'out' && free(r) <= 0) || (st.filter === 'low' && free(r) <= r.min_level) || (st.filter === 'backordered' && r.backordered > 0)));
    const chips = [['', t('common.all')], ['low', t('inv.low')], ['out', t('inv.out')], ['backordered', t('inv.withBackorders')]];
    clear(chipsBox).append(...chips.map(([v, l]) => h('button', { class: 'chip ' + (st.filter === v ? 'on' : ''), onclick: () => { st.filter = v; draw(); } }, l)));
    body.append(h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('inv.sku'), render: r => h('span', { dir: 'ltr' }, r.sku) },
        { label: t('inv.product'), render: r => prodCell(r.sku, r.name, r.pack_desc || '') },
        { label: t('inv.category'), render: r => catName(r) },
        { label: t('inv.onHand'), render: r => st.wh ? r.wh_qty : r.on_hand, align: 'end', cls: 'num' },
        whs.length > 1 && !st.wh ? { label: t('wh.title'), render: r => !whs.some(w => r.by_warehouse[w.id]) ? '—' : h('div', { class: 'muted small', dir: 'ltr' }, whs.map(w => (r.by_warehouse[w.id] || 0) ? h('div', {}, w.code + ': ' + r.by_warehouse[w.id]) : null)) } : null,
        { label: t('inv.reserved'), render: r => r.reserved || '—', align: 'end', cls: 'num' },
        { label: t('inv.available'), render: r => h('div', {}, pill(r.available, free(r) <= 0 ? 'bad' : free(r) <= r.min_level ? 'warn' : 'ok'), r.from_source ? h('div', { class: 'muted tiny' }, t('un.inside', { n: r.from_source })) : null), align: 'end' },
        { label: t('inv.backordered'), render: r => r.backordered ? pill(r.backordered, 'warn') : '—', align: 'end' },
        { label: t('inv.minLevel'), render: r => r.min_level, align: 'end', cls: 'num' },
        isAdmin ? { label: '', render: r => h('div', { class: 'row nw' }, btn(t('inv.adjust'), { small: true, onclick: () => adjust(r) }), btn(t('inv.history'), { small: true, onclick: () => history_(r) })) } : null,
      ].filter(Boolean), rows) : empty('📦', t('common.noResults'))));
  }

  async function batchesTab() {
    body.append(spinner());
    const rows = await api.get('/admin/batches?filter=' + st.bf);
    const chips = h('div', { class: 'chips' }, ['active', 'expiring', 'expired', 'all'].map(k =>
      h('button', { class: 'chip ' + (st.bf === k ? 'on' : ''), onclick: () => { st.bf = k; draw(); } }, t('bt.f_' + k))));
    const stateCell = b => b.expiry_date == null ? h('span', { class: 'muted' }, t('bt.noExpiry'))
      : h('div', {}, fmtDate(b.expiry_date), ' ', pill(b.state === 'expired' ? t('bt.daysAgo', { n: -b.days_left }) : t('bt.days', { n: b.days_left }), b.state === 'expired' ? 'bad' : b.state === 'expiring' ? 'warn' : 'ok'));
    clear(body).append(h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('bt.help')), chips,
      h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('inv.sku'), render: b => h('span', { dir: 'ltr' }, b.sku) },
        { label: t('inv.product'), render: b => prodCell(b.sku, b.name, null, { size: 'sm', bold: false }) },
        { label: t('bt.batch'), render: b => b.batch_no ? h('span', { dir: 'ltr' }, b.batch_no) : '—' },
        whs.length > 1 ? { label: t('wh.title'), render: b => b.warehouse_name || '—' } : null,
        { label: t('inv.expiry'), render: stateCell },
        { label: t('bt.remaining'), render: b => b.qty_received == null ? b.qty_remaining : b.qty_remaining + ' / ' + b.qty_received, align: 'end', cls: 'num' },
        { label: t('bt.cost'), render: b => b.unit_cost_p == null ? '—' : money(b.unit_cost_p), align: 'end' },
        { label: t('bt.received'), render: b => b.received_at ? fmtDate(b.received_at) : '—' },
        { label: '', render: b => b.id && b.qty_remaining > 0 ? btn(t('bt.writeOff'), { small: true, onclick: () => writeOff(b) }) : null },
      ].filter(Boolean), rows) : empty('📦', t('bt.none')))));
  }

  function writeOff(b) {
    const q = h('input', { type: 'number', min: 1, max: b.qty_remaining, value: b.qty_remaining, dir: 'ltr' }), note = h('input', {});
    modal({
      title: `${b.name} · ${b.batch_no}`,
      body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('bt.writeOffHelp', { n: b.qty_remaining })),
        h('label', { class: 'f' }, t('bt.qty'), q), h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('bt.writeOff'), { kind: 'danger', onclick: async () => {
        const n = +q.value;
        if (!(n > 0 && n <= b.qty_remaining)) return toast(t('err.invalid_qty'), 'bad');
        try { await api.post('/admin/inventory/adjust', { product_id: b.product_id, delta: -n, batch_id: b.id, note: note.value }); toast(t('bt.written'), 'ok'); close(); ctx.refreshBadge(); load(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function receiptsTab() {
    body.append(spinner());
    const rs = await api.get('/admin/inventory/receipts');
    clear(body).append(h('div', { class: 'card flush' }, rs.length ? table([
      { label: t('ord.code'), render: r => r.code }, { label: t('ord.created'), render: r => fmtDateTime(r.created_at) },
      whs.length > 1 ? { label: t('wh.title'), render: r => r.warehouse_name || '—' } : null,
      { label: t('inv.supplierRef'), render: r => r.supplier_ref || '—' }, { label: t('inv.lines'), render: r => r.lines, align: 'end' },
      { label: t('inv.units'), render: r => r.units, align: 'end' }, { label: t('ord.by'), render: r => r.by_name },
    ].filter(Boolean), rs) : empty('🚚', t('inv.noReceipts'))));
  }

  function whSelect(sel) {
    const def = (whs.find(w => w.is_default) || whs[0] || {}).id;
    return h('select', {}, whs.map(w => h('option', { value: w.id, selected: String(w.id) === String(sel || def) }, w.name + (w.is_default ? ' ★' : ''))));
  }

  function receive() {
    const dl = h('datalist', { id: 'plist' }, stock.filter(s => s.active).map(s => h('option', { value: `${s.sku} — ${s.name}` })));
    const byLabel = new Map(stock.map(s => [`${s.sku} — ${s.name}`, s]));
    const lines = h('div', { class: 'stack' }), rowsRef = [];
    const addLine = () => {
      const p = h('input', { list: 'plist', placeholder: t('inv.pickProduct'), dir: 'ltr' }), q = h('input', { type: 'number', min: 1, placeholder: t('ord.qty'), dir: 'ltr' });
      const bn = h('input', { dir: 'ltr', placeholder: t('inv.optional') }), ex = h('input', { type: 'date', dir: 'ltr' }), uc = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: t('inv.optional') });
      const row = h('div', { class: 'card stack', style: { padding: '10px', gap: '8px' } },
        h('div', { class: 'grid', style: { gridTemplateColumns: '1fr 110px auto', alignItems: 'end' } }, h('label', { class: 'f' }, t('inv.product'), withPreview(p)), h('label', { class: 'f' }, t('ord.qty'), q),
          h('button', { class: 'iconbtn', type: 'button', onclick: () => { row.remove(); rowsRef.splice(rowsRef.indexOf(e), 1); } }, svg('trash'))),
        h('div', { class: 'grid g3' }, h('label', { class: 'f' }, t('inv.batchNo'), bn), h('label', { class: 'f' }, t('inv.expiry'), ex), h('label', { class: 'f' }, t('inv.unitCost'), uc)));
      const e = { p, q, bn, ex, uc }; rowsRef.push(e); lines.append(row); return e;
    };
    addLine(); addLine(); addLine();
    // scanner box: a GS1-128 label (GTIN + batch + expiry + count) or a plain barcode fills a line by itself
    const scan = h('input', { type: 'text', dir: 'ltr', autocomplete: 'off', placeholder: t('inv.scanLine') });
    scan.addEventListener('keydown', async ev => {
      if (ev.key !== 'Enter') return; ev.preventDefault();
      const raw = scan.value.trim(); if (!raw) return; scan.value = '';
      try {
        const r = await api.get('/barcode/resolve?code=' + encodeURIComponent(raw));
        const s = byLabel.get(`${r.product.sku} \u2014 ${r.product.name}`); if (!s) return toast(t('err.code_unknown'), 'bad');
        const same = rowsRef.find(x => x.p.value === `${s.sku} \u2014 ${s.name}` && (x.bn.value || '') === (r.batch_no || '') && (x.ex.value || '') === (r.expiry_date || ''));
        const row = same || rowsRef.find(x => !x.p.value && !x.q.value) || addLine();
        if (same) row.q.value = (+row.q.value || 0) + r.qty;
        else { row.p.value = `${s.sku} \u2014 ${s.name}`; row.p.dispatchEvent(new Event('input')); row.q.value = r.qty; row.bn.value = r.batch_no || ''; row.ex.value = r.expiry_date || ''; }
        toast(`${s.sku} \u00d7 ${r.qty}` + (r.batch_no ? ` \u00b7 ${r.batch_no}` : '') + (r.expiry_date ? ` \u00b7 ${r.expiry_date}` : ''), 'ok');
      } catch (e) { toast(errMsg(e), 'bad'); }
      scan.focus();
    });
    const ref = h('input', { placeholder: t('inv.supplierRefPh') }), note = h('input', {});
    const wsel = whSelect();
    modal({
      title: t('inv.receive'), wide: true,
      body: h('div', { class: 'stack' }, dl, h('div', { class: 'notice' }, t('inv.receiveHelp')), h('label', { class: 'f' }, t('inv.scanLabel'), scan), whs.length > 1 ? h('label', { class: 'f' }, t('wh.receiveInto'), wsel) : null, lines, btn(t('inv.addLine'), { small: true, icon: 'plus', onclick: addLine }),
        h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('inv.supplierRef'), ref), h('label', { class: 'f' }, t('ord.note'), note))),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('inv.post'), { kind: 'primary', onclick: async () => {
        const items = [];
        for (const { p, q, bn, ex, uc } of rowsRef) {
          if (!p.value && !q.value) continue;
          const s = byLabel.get(p.value);
          if (!s || !(+q.value > 0)) return toast(t('inv.badLine'), 'bad');
          const cost = uc.value.trim() === '' ? null : poundsToPence(uc.value);
          if (cost != null && !(cost >= 0)) return toast(t('err.invalid_cost'), 'bad');
          items.push({ product_id: s.id, qty: +q.value, batch_no: bn.value.trim() || null, expiry_date: ex.value || null, unit_cost_p: cost });
        }
        try {
          const r = await api.post('/admin/inventory/receipts', { items, supplier_ref: ref.value, note: note.value, warehouse_id: wsel.value || null });
          toast(r.allocations.length ? t('inv.postedAlloc', { code: r.code, n: r.allocations.length }) : t('inv.posted', { code: r.code }), 'ok'); close(); ctx.refreshBadge(); load();
        } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  function adjust(r) {
    const wsel = whSelect(st.wh);
    const delta = h('input', { type: 'number', placeholder: '+10 / -3', dir: 'ltr' }), min = h('input', { type: 'number', min: 0, value: r.min_level, dir: 'ltr' }), note = h('input', {});
    modal({
      title: r.name, body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('inv.adjustHelp', { onHand: r.on_hand, reserved: r.reserved })),
        whs.length > 1 ? h('label', { class: 'f' }, t('wh.title'), wsel) : null,
        h('label', { class: 'f' }, t('inv.delta'), delta), h('label', { class: 'f' }, t('inv.minLevel'), min), h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        try {
          if (+delta.value) await api.post('/admin/inventory/adjust', { product_id: r.id, delta: +delta.value, note: note.value, warehouse_id: wsel.value || null });
          if (+min.value !== r.min_level) await api.put(`/admin/inventory/${r.id}/min-level`, { min_level: +min.value });
          toast(t('common.saved'), 'ok'); close(); load();
        } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function history_(r) {
    const mv = await api.get(`/admin/inventory/${r.id}/movements`);
    modal({ title: r.name + ' — ' + t('inv.history'), wide: true, body: mv.length ? table([
      { label: t('ord.created'), render: m => fmtDateTime(m.created_at) }, { label: t('common.type'), render: m => t('mv.' + m.type) },
      { label: t('inv.onHand'), render: m => m.qty ? (m.qty > 0 ? '+' : '') + m.qty : '—', align: 'end' },
      { label: t('inv.reserved'), render: m => m.reserved_delta ? (m.reserved_delta > 0 ? '+' : '') + m.reserved_delta : '—', align: 'end' },
      { label: t('ord.by'), render: m => m.by_name || t('mv.system') }, { label: t('ord.note'), render: m => m.note || '' },
    ], mv) : empty('📜', t('common.noResults')) });
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'row between' }, isAdmin ? h('div', {}) : h('div', { class: 'notice grow' }, t('inv.readOnly')),
    isAdmin ? btn(t('inv.receive'), { kind: 'primary', icon: 'plus', onclick: receive }) : null), tabs, toolbar, body));
  await load();
}
