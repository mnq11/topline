import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDateTime, empty, clear, spinner, prodCell, withPreview } from '../ui.js';

export default async function (view, params, ctx) {
  const role = ctx.S.user.role, isAdmin = role === 'admin', canMove = ['admin', 'warehouse'].includes(role);
  ctx.setTitle(t('nav.warehouses'));
  const st = { tab: 'list' };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  let whs = [];

  async function load() { whs = await api.get('/warehouses'); draw(); }

  function drawTabs() {
    const list = canMove ? ['list', 'transfers'] : ['list'];
    clear(tabs).append(...list.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('wh.tab_' + k))));
  }

  function draw() {
    drawTabs(); clear(body);
    if (st.tab === 'transfers') return transfersTab();
    body.append(h('div', { class: 'card flush' }, table([
      { label: t('ord.code'), render: w => w.code },
      { label: t('wh.name'), render: w => h('div', {}, h('b', {}, w.name), ' ', w.is_default ? pill(t('wh.default'), 'ok') : null, w.active ? null : pill(t('wh.inactive'), 'warn'),
        h('div', { class: 'muted small' }, [w.address, w.city, w.postcode].filter(Boolean).join(', '))) },
      { label: t('wh.units'), render: w => w.units, align: 'end', cls: 'num' },
      { label: t('wh.products'), render: w => w.products, align: 'end', cls: 'num' },
      { label: t('wh.batches'), render: w => w.batches, align: 'end', cls: 'num' },
      { label: '', render: w => h('div', { class: 'row nw' },
        canMove ? btn(t('wh.viewStock'), { small: true, onclick: () => viewStock(w) }) : null,
        isAdmin ? btn(t('common.edit'), { small: true, onclick: () => edit(w) }) : null) },
    ], whs)));
  }

  async function transfersTab() {
    body.append(spinner());
    const rs = await api.get('/warehouses/transfers');
    clear(body).append(h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('wh.transferHelp')),
      h('div', { class: 'card flush' }, rs.length ? table([
        { label: t('ord.code'), render: r => r.code }, { label: t('ord.created'), render: r => fmtDateTime(r.created_at) },
        { label: t('wh.from'), render: r => r.from_name }, { label: t('wh.to'), render: r => r.to_name },
        { label: t('wh.products'), render: r => r.products, align: 'end' }, { label: t('inv.units'), render: r => r.units, align: 'end' },
        { label: t('ord.by'), render: r => r.by_name }, { label: t('ord.note'), render: r => r.note || '' },
      ], rs, { onRow: r => showTransfer(r.id) }) : empty('⇄', t('wh.noTransfers')))));
  }

  async function showTransfer(id) {
    const tr = await api.get('/warehouses/transfers/' + id);
    modal({ title: `${tr.code} · ${tr.from_name} → ${tr.to_name}`, wide: true, body: table([
      { label: t('inv.sku'), render: i => h('span', { dir: 'ltr' }, i.sku) }, { label: t('inv.product'), render: i => prodCell(i.sku, i.name, null, { size: 'sm', bold: false }) },
      { label: t('bt.batch'), render: i => i.batch_no || '—' }, { label: t('inv.expiry'), render: i => i.expiry_date || '—' },
      { label: t('ord.qty'), render: i => i.qty, align: 'end' },
    ], tr.items) });
  }

  async function viewStock(w) {
    const rows = await api.get(`/warehouses/${w.id}/stock`);
    modal({ title: w.name, wide: true, body: rows.length ? table([
      { label: t('inv.sku'), render: r => h('span', { dir: 'ltr' }, r.sku) }, { label: t('inv.product'), render: r => prodCell(r.sku, r.name, null, { size: 'sm', bold: false }) },
      { label: t('inv.onHand'), render: r => r.qty, align: 'end', cls: 'num' }, { label: t('wh.batches'), render: r => r.batches || '—', align: 'end' },
    ], rows) : empty('📦', t('wh.emptyWarehouse')) });
  }

  function edit(w) {
    const f = {}, fld = (k, label, el) => { f[k] = el; return h('label', { class: 'f' }, label, el); };
    const v = k => (w && w[k]) || '';
    const act = h('input', { type: 'checkbox', checked: !w || !!w.active }), def = h('input', { type: 'checkbox', checked: !!(w && w.is_default) });
    modal({
      title: w ? w.name : t('wh.new'),
      body: h('div', { class: 'stack' }, h('div', { class: 'grid g2' },
        fld('name', t('wh.name'), h('input', { value: v('name') })), fld('phone', t('acc.phone'), h('input', { value: v('phone'), dir: 'ltr' })),
        fld('address', t('acc.address'), h('input', { value: v('address') })), fld('city', t('acc.city'), h('input', { value: v('city') })),
        fld('postcode', t('acc.postcode'), h('input', { value: v('postcode'), dir: 'ltr' })), fld('notes', t('ord.note'), h('input', { value: v('notes') }))),
        w ? h('label', { class: 'check' }, act, t('wh.active')) : null, w ? h('label', { class: 'check' }, def, t('wh.makeDefault')) : null),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const data = {}; for (const k of Object.keys(f)) data[k] = f[k].value;
        try {
          if (w) { data.active = act.checked; data.is_default = def.checked; await api.put('/admin/warehouses/' + w.id, data); } else await api.post('/admin/warehouses', data);
          toast(t('common.saved'), 'ok'); close(); load();
        } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function transfer() {
    const active = whs.filter(w => w.active);
    if (active.length < 2) return toast(t('wh.needTwo'), 'bad');
    const from = h('select', {}, active.map(w => h('option', { value: w.id }, w.name))), to = h('select', {}, active.map((w, i) => h('option', { value: w.id, selected: i === 1 }, w.name)));
    const note = h('input', {}), lines = h('div', { class: 'stack' }), rowsRef = [];
    let avail = [];
    const dl = h('datalist', { id: 'tplist' });
    async function loadAvail() { avail = await api.get(`/warehouses/${from.value}/stock`); clear(dl).append(...avail.map(a => h('option', { value: `${a.sku} — ${a.name}` }))); }
    const addLine = () => {
      const p = h('input', { list: 'tplist', placeholder: t('inv.pickProduct'), dir: 'ltr' }), q = h('input', { type: 'number', min: 1, placeholder: t('ord.qty'), dir: 'ltr' });
      const e = { p, q };
      const row = h('div', { class: 'grid', style: { gridTemplateColumns: '1fr 110px auto', alignItems: 'end' } }, h('label', { class: 'f' }, t('inv.product'), withPreview(p)), h('label', { class: 'f' }, t('ord.qty'), q),
        h('button', { class: 'iconbtn', type: 'button', onclick: () => { row.remove(); rowsRef.splice(rowsRef.indexOf(e), 1); } }, '×'));
      rowsRef.push(e); lines.append(row);
    };
    from.addEventListener('change', async () => { await loadAvail(); rowsRef.forEach(r => { r.p.value = ''; r.q.value = ''; }); });
    await loadAvail(); addLine(); addLine();
    modal({
      title: t('wh.newTransfer'), wide: true,
      body: h('div', { class: 'stack' }, dl, h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('wh.from'), from), h('label', { class: 'f' }, t('wh.to'), to)),
        lines, btn(t('inv.addLine'), { small: true, icon: 'plus', onclick: addLine }), h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('wh.doTransfer'), { kind: 'primary', onclick: async () => {
        const byLabel = new Map(avail.map(a => [`${a.sku} — ${a.name}`, a])), items = [];
        for (const { p, q } of rowsRef) {
          if (!p.value && !q.value) continue;
          const a = byLabel.get(p.value);
          if (!a || !(+q.value > 0)) return toast(t('inv.badLine'), 'bad');
          if (+q.value > a.qty) return toast(t('err.transfer_short'), 'bad');
          items.push({ product_id: a.product_id, qty: +q.value });
        }
        try { const r = await api.post('/warehouses/transfers', { from_id: +from.value, to_id: +to.value, items, note: note.value }); toast(t('wh.transferred', { code: r.code }), 'ok'); close(); st.tab = 'transfers'; load(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('div', { class: 'notice grow' }, t('wh.help')),
    h('div', { class: 'row' }, canMove ? btn(t('wh.newTransfer'), { icon: 'plus', onclick: transfer }) : null, isAdmin ? btn(t('wh.new'), { kind: 'primary', icon: 'plus', onclick: () => edit(null) }) : null)), tabs, body));
  await load();
}
