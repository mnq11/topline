import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, empty, clear, spinner, money, poundsToPence, prodCell, withPreview } from '../ui.js';

const TONE = { draft: '', ordered: 'info', partial: 'warn', received: 'ok', cancelled: 'bad', open: 'warn', part_paid: 'warn', paid: 'ok', void: 'bad' };
const METHODS = ['bank_transfer', 'cash', 'card', 'cheque', 'other'];
const today = () => new Date().toISOString().slice(0, 10);

export default async function (view, params, ctx) {
  const role = ctx.S.user.role, canFin = ['admin', 'accountant'].includes(role), canRecv = ['admin', 'warehouse'].includes(role);
  ctx.setTitle(t('nav.purchasing'));
  const st = { tab: ['orders', 'suppliers', 'bills', 'ageing'].includes(params.parts[1]) ? params.parts[1] : 'orders', status: '', bills: 'unpaid' };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  let suppliers = [], whs = [], products = [];

  async function loadRefs() {
    [suppliers, whs, products] = await Promise.all([api.get('/purchasing/suppliers?all=1'), api.get('/warehouses'), api.get('/purchasing/products')]);
    whs = whs.filter(w => w.active);
  }
  const supplierSel = (sel, onlyActive = true) => h('select', {}, suppliers.filter(s => !onlyActive || s.active || s.id === sel).map(s => h('option', { value: s.id, selected: s.id === sel }, s.name)));
  const dateIn = v => h('input', { type: 'date', dir: 'ltr', value: v || '' });
  const poPill = s => pill(t('po.st_' + s), TONE[s]);
  const billPill = b => b.overdue ? pill(t('bill.overdue'), 'bad') : pill(t('bill.st_' + b.status), TONE[b.status]);

  function drawTabs() {
    const list = canFin ? ['orders', 'suppliers', 'bills', 'ageing'] : ['orders', 'suppliers'];
    clear(tabs).append(...list.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('pu.tab_' + k))));
  }

  async function draw() {
    drawTabs(); clear(body).append(spinner());
    try { await ({ orders: ordersTab, suppliers: suppliersTab, bills: billsTab, ageing: ageingTab })[st.tab](); }
    catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  // ---------------------------------------------------------------- orders
  async function ordersTab() {
    const rows = await api.get('/purchasing/orders' + (st.status ? '?status=' + st.status : ''));
    const chips = h('div', { class: 'chips' }, ['', 'draft', 'ordered', 'partial', 'received', 'cancelled'].map(k =>
      h('button', { class: 'chip ' + (st.status === k ? 'on' : ''), onclick: () => { st.status = k; draw(); } }, k ? t('po.st_' + k) : t('common.all'))));
    clear(body).append(h('div', { class: 'stack' }, chips, h('div', { class: 'card flush' }, rows.length ? table([
      { label: t('ord.code'), render: r => r.code }, { label: t('pu.supplier'), render: r => r.supplier_name },
      { label: t('wh.title'), render: r => r.warehouse_name }, { label: t('common.status'), render: r => poPill(r.status) },
      { label: t('inv.units'), render: r => `${r.units_received} / ${r.units}`, align: 'end', cls: 'num' },
      { label: t('pu.net'), render: r => money(r.net_p), align: 'end', cls: 'num' },
      { label: t('pu.expected'), render: r => fmtDate(r.expected_date) },
    ], rows, { onRow: r => showPO(r.id) }) : empty('🧾', t('po.none')))));
    if (params.parts[2] && st.tab === 'orders') { const id = params.parts[2]; params.parts[2] = null; showPO(+id); }
  }

  function lineEditor(initial = []) {
    const box = h('div', { class: 'stack' }), refs = [];
    const dl = h('datalist', { id: 'pu_prod' }, products.map(p => h('option', { value: `${p.sku} — ${p.name}` })));
    const byLabel = new Map(products.map(p => [`${p.sku} — ${p.name}`, p]));
    const add = (ln) => {
      const p = h('input', { list: 'pu_prod', dir: 'ltr', placeholder: t('inv.pickProduct') }), q = h('input', { type: 'number', min: 1, dir: 'ltr', placeholder: t('ord.qty') });
      const c = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: '£' }), v = h('input', { type: 'number', min: 0, max: 100, dir: 'ltr', placeholder: '%' });
      if (ln) { const pr = products.find(x => x.id === ln.product_id); p.value = pr ? `${pr.sku} — ${pr.name}` : ''; q.value = ln.qty; c.value = (ln.unit_cost_p / 100).toFixed(2); v.value = ln.vat_rate; }
      p.addEventListener('change', () => { const pr = byLabel.get(p.value); if (pr) { if (!c.value && pr.cost_p != null) c.value = (pr.cost_p / 100).toFixed(2); if (v.value === '') v.value = pr.vat_rate; } });
      const e = { p, q, c, v };
      const row = h('div', { class: 'grid', style: { gridTemplateColumns: '1fr 90px 100px 70px auto', alignItems: 'end' } },
        h('label', { class: 'f' }, t('inv.product'), withPreview(p)), h('label', { class: 'f' }, t('ord.qty'), q), h('label', { class: 'f' }, t('pu.unitCost'), c), h('label', { class: 'f' }, 'VAT %', v),
        h('button', { class: 'iconbtn', type: 'button', onclick: () => { row.remove(); refs.splice(refs.indexOf(e), 1); } }, '×'));
      refs.push(e); box.append(row);
    };
    (initial.length ? initial : [null, null]).forEach(add);
    return {
      el: h('div', { class: 'stack' }, dl, box, btn(t('inv.addLine'), { small: true, icon: 'plus', onclick: () => add(null) })),
      value() {
        const out = [];
        for (const { p, q, c, v } of refs) {
          if (!p.value && !q.value) continue;
          const pr = byLabel.get(p.value);
          if (!pr || !(+q.value > 0)) throw new Error(t('inv.badLine'));
          const cost = poundsToPence(c.value);
          if (!(cost >= 0)) throw new Error(t('pu.needCost'));
          out.push({ product_id: pr.id, qty: +q.value, unit_cost_p: cost, vat_rate: v.value === '' ? pr.vat_rate : +v.value });
        }
        return out;
      },
    };
  }

  function editPO(po) {
    const sup = supplierSel(po && po.supplier_id), wsel = h('select', {}, whs.map(w => h('option', { value: w.id, selected: po ? w.id === po.warehouse_id : w.is_default }, w.name)));
    const exp = dateIn(po && po.expected_date), ref = h('input', { value: (po && po.supplier_ref) || '' }), note = h('input', { value: (po && po.note) || '' });
    const lines = lineEditor(po ? po.items : []);
    modal({
      title: po ? po.code : t('po.new'), wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('pu.supplier'), sup), h('label', { class: 'f' }, t('po.deliverTo'), wsel),
        h('label', { class: 'f' }, t('pu.expected'), exp), h('label', { class: 'f' }, t('pu.supplierRef'), ref)), lines.el, h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        try {
          const data = { supplier_id: +sup.value, warehouse_id: +wsel.value, expected_date: exp.value || null, supplier_ref: ref.value, note: note.value, items: lines.value() };
          const r = po ? await api.put('/purchasing/orders/' + po.id, data) : await api.post('/purchasing/orders', data);
          toast(t('common.saved'), 'ok'); close(); st.tab = 'orders'; await draw(); showPO(r.id);
        } catch (e) { toast(e.message && !e.status ? e.message : errMsg(e), 'bad'); }
      } })],
    });
  }

  async function showPO(id) {
    const po = await api.get('/purchasing/orders/' + id);
    const act = (label, fn, opts = {}) => btn(label, Object.assign({ small: true, onclick: async () => {
      try { if (opts.confirm && !await confirmBox(opts.confirm, { danger: true })) return; await fn(); document.querySelector('.modal-bg')?.remove(); await draw(); showPO(id); }
      catch (e) { toast(errMsg(e), 'bad'); }
    } }, opts.btn || {}));
    const actions = [];
    if (canFin && po.status === 'draft') actions.push(btn(t('common.edit'), { small: true, onclick: () => { document.querySelector('.modal-bg')?.remove(); editPO(po); } }), act(t('po.send'), () => api.post(`/purchasing/orders/${id}/send`), { btn: { kind: 'primary' } }));
    if (canRecv && ['ordered', 'partial'].includes(po.status)) actions.push(btn(t('po.receive'), { small: true, kind: 'primary', onclick: () => { document.querySelector('.modal-bg')?.remove(); receivePO(po); } }));
    if (canFin && po.status === 'partial') actions.push(act(t('po.close'), () => api.post(`/purchasing/orders/${id}/close`), { confirm: t('po.closeConfirm') }));
    if (canFin && ['draft', 'ordered'].includes(po.status)) actions.push(act(t('po.cancel'), () => api.post(`/purchasing/orders/${id}/cancel`), { confirm: t('po.cancelConfirm'), btn: { kind: 'danger' } }));
    if (canFin && po.received_value_p > 0) actions.push(btn(t('bill.fromPO'), { small: true, onclick: () => { document.querySelector('.modal-bg')?.remove(); billFromPO(po); } }));
    modal({
      title: `${po.code} · ${po.supplier_name}`, wide: true,
      body: h('div', { class: 'stack' },
        h('div', { class: 'row between' }, h('div', { class: 'muted' }, `${t('wh.title')}: ${po.warehouse_name} · ${t('pu.expected')}: ${fmtDate(po.expected_date)}`), poPill(po.status)),
        table([
          { label: t('inv.sku'), render: i => h('span', { dir: 'ltr' }, i.sku) }, { label: t('inv.product'), render: i => prodCell(i.sku, i.name, null, { size: 'sm', bold: false }) },
          { label: t('ord.qty'), render: i => i.qty, align: 'end' }, { label: t('po.received'), render: i => i.qty_received, align: 'end' },
          { label: t('pu.unitCost'), render: i => money(i.unit_cost_p), align: 'end' }, { label: 'VAT', render: i => i.vat_rate + '%', align: 'end' },
          { label: t('pu.net'), render: i => money(i.qty * i.unit_cost_p), align: 'end' },
        ], po.items),
        h('div', { class: 'row between' }, h('div', { class: 'muted small' }, po.note || ''), h('div', { class: 'num', style: { fontWeight: 700 } }, `${t('pu.net')} ${money(po.net_p)} · VAT ${money(po.vat_p)} · ${t('pu.total')} ${money(po.total_p)}`)),
        po.bills.length ? h('div', { class: 'muted small' }, t('bill.linked') + ': ' + po.bills.map(b => b.code).join(', ')) : null,
        h('div', { class: 'row' }, actions)),
    });
  }

  function receivePO(po) {
    const refs = po.items.filter(i => i.qty > i.qty_received).map(i => ({ i, q: h('input', { type: 'number', min: 0, max: i.qty - i.qty_received, value: i.qty - i.qty_received, dir: 'ltr' }),
      b: h('input', { dir: 'ltr', placeholder: t('inv.optional') }), e: h('input', { type: 'date', dir: 'ltr' }) }));
    const note = h('input', {});
    modal({
      title: `${t('po.receive')} · ${po.code}`, wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('po.receiveHelp', { wh: po.warehouse_name })),
        ...refs.map(({ i, q, b, e }) => h('div', { class: 'card stack', style: { padding: '10px', gap: '8px' } }, prodCell(i.sku, i.name, i.sku, { size: 'lg' }),
          h('div', { class: 'grid g3' }, h('label', { class: 'f' }, `${t('ord.qty')} (${t('po.outstanding', { n: i.qty - i.qty_received })})`, q), h('label', { class: 'f' }, t('inv.batchNo'), b), h('label', { class: 'f' }, t('inv.expiry'), e)))),
        h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('po.post'), { kind: 'primary', onclick: async () => {
        try {
          const lines = refs.filter(r => +r.q.value > 0).map(r => ({ item_id: r.i.id, qty: +r.q.value, batch_no: r.b.value.trim() || null, expiry_date: r.e.value || null }));
          const r = await api.post(`/purchasing/orders/${po.id}/receive`, { lines, note: note.value });
          toast(t('inv.posted', { code: r.receipt.code }), 'ok'); close(); await draw(); showPO(po.id);
        } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  function billFromPO(po) {
    const no = h('input', { dir: 'ltr' }), d = dateIn(today());
    modal({
      title: t('bill.fromPO'),
      body: h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('bill.fromPOHelp', { amount: money(po.received_value_p) })), h('label', { class: 'f' }, t('bill.supplierInvoice'), no), h('label', { class: 'f' }, t('bill.date'), d)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        try { const b = await api.post('/purchasing/bills', { po_id: po.id, supplier_invoice_no: no.value, bill_date: d.value || null }); toast(t('common.saved'), 'ok'); close(); st.tab = 'bills'; await draw(); showBill(b.id); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  // ---------------------------------------------------------------- suppliers
  async function suppliersTab() {
    await loadRefs();
    clear(body).append(h('div', { class: 'card flush' }, suppliers.length ? table([
      { label: t('ord.code'), render: s => s.code }, { label: t('wh.name'), render: s => h('div', {}, h('b', {}, s.name), s.active ? null : ' ', s.active ? null : pill(t('wh.inactive'), 'warn'), h('div', { class: 'muted small' }, [s.contact_name, s.phone].filter(Boolean).join(' · '))) },
      { label: t('pu.terms'), render: s => t('pu.days', { n: s.payment_terms_days }), align: 'end' },
      { label: t('pu.openOrders'), render: s => s.open_orders || '—', align: 'end' },
      canFin ? { label: t('pu.owed'), render: s => s.owed_p ? money(s.owed_p) : '—', align: 'end', cls: 'num' } : null,
      { label: '', render: s => canFin ? h('div', { class: 'row nw' }, btn(t('common.edit'), { small: true, onclick: () => editSupplier(s) }), btn(t('pu.statement'), { small: true, onclick: () => statement(s) })) : null },
    ].filter(Boolean), suppliers) : empty('🏭', t('pu.noSuppliers'))));
  }

  function editSupplier(s) {
    const f = {}, fld = (k, label, el) => { f[k] = el; return h('label', { class: 'f' }, label, el); };
    const v = k => (s && s[k]) || '';
    const act = h('input', { type: 'checkbox', checked: !s || !!s.active });
    modal({
      title: s ? s.name : t('pu.newSupplier'), wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'grid g2' }, fld('name', t('wh.name'), h('input', { value: v('name') })), fld('contact_name', t('acc.contact'), h('input', { value: v('contact_name') })),
        fld('email', t('login.email'), h('input', { type: 'email', dir: 'ltr', value: v('email') })), fld('phone', t('acc.phone'), h('input', { dir: 'ltr', value: v('phone') })),
        fld('address', t('acc.address'), h('input', { value: v('address') })), fld('city', t('acc.city'), h('input', { value: v('city') })),
        fld('postcode', t('acc.postcode'), h('input', { dir: 'ltr', value: v('postcode') })), fld('vat_number', t('pu.vatNumber'), h('input', { dir: 'ltr', value: v('vat_number') })),
        fld('payment_terms_days', t('pu.terms'), h('input', { type: 'number', min: 0, max: 365, dir: 'ltr', value: s ? s.payment_terms_days : 30 })), fld('notes', t('ord.note'), h('input', { value: v('notes') }))),
        s ? h('label', { class: 'check' }, act, t('wh.active')) : null),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const data = {}; for (const k of Object.keys(f)) data[k] = f[k].value;
        if (s) data.active = act.checked ? 1 : 0;
        try { if (s) await api.put('/purchasing/suppliers/' + s.id, data); else await api.post('/purchasing/suppliers', data); toast(t('common.saved'), 'ok'); close(); draw(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function statement(s) {
    const r = await api.get(`/purchasing/suppliers/${s.id}/statement`);
    modal({ title: `${t('pu.statement')} · ${s.name}`, wide: true, body: r.lines.length ? h('div', { class: 'stack' }, table([
      { label: t('bill.date'), render: l => fmtDate(l.date) }, { label: t('ord.code'), render: l => l.code }, { label: t('pu.supplierRef'), render: l => l.reference || '—' },
      { label: t('pu.debit'), render: l => l.amount_p > 0 ? money(l.amount_p) : '', align: 'end' }, { label: t('pu.credit'), render: l => l.amount_p < 0 ? money(-l.amount_p) : '', align: 'end' },
      { label: t('pu.balance'), render: l => money(l.balance_p), align: 'end', cls: 'num' }], r.lines), h('b', {}, t('pu.owed') + ': ' + money(r.balance_p))) : empty('📄', t('common.noResults')) });
  }

  // ---------------------------------------------------------------- bills
  async function billsTab() {
    await loadRefs();
    const rows = await api.get('/purchasing/bills?status=' + (st.bills === 'all' ? '' : st.bills));
    const chips = h('div', { class: 'chips' }, ['unpaid', 'paid', 'all'].map(k => h('button', { class: 'chip ' + (st.bills === k ? 'on' : ''), onclick: () => { st.bills = k; draw(); } }, t('bill.f_' + k))));
    clear(body).append(h('div', { class: 'stack' }, h('div', { class: 'row between' }, chips, btn(t('bill.new'), { kind: 'primary', icon: 'plus', onclick: newBill })),
      h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('ord.code'), render: b => b.code }, { label: t('pu.supplier'), render: b => b.supplier_name }, { label: t('bill.supplierInvoice'), render: b => b.supplier_invoice_no || '—' },
        { label: t('bill.date'), render: b => fmtDate(b.bill_date) }, { label: t('invoice.due'), render: b => fmtDate(b.due_date) }, { label: t('common.status'), render: billPill },
        { label: t('pu.total'), render: b => money(b.total_p), align: 'end', cls: 'num' }, { label: t('invoice.balance'), render: b => money(b.due_left_p), align: 'end', cls: 'num' },
      ], rows, { onRow: b => showBill(b.id) }) : empty('🧾', t('bill.none')))));
  }

  function newBill() {
    const sup = supplierSel(null), no = h('input', { dir: 'ltr' }), net = h('input', { inputmode: 'decimal', dir: 'ltr' }), vat = h('input', { inputmode: 'decimal', dir: 'ltr', value: '0.00' });
    const d = dateIn(today()), due = dateIn(''), note = h('input', {});
    modal({
      title: t('bill.new'), wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('pu.supplier'), sup), h('label', { class: 'f' }, t('bill.supplierInvoice'), no),
        h('label', { class: 'f' }, t('pu.net') + ' (£)', net), h('label', { class: 'f' }, 'VAT (£)', vat), h('label', { class: 'f' }, t('bill.date'), d), h('label', { class: 'f' }, t('invoice.due'), due, h('span', { class: 'hint' }, t('bill.dueHint')))),
        h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const n = poundsToPence(net.value), v = poundsToPence(vat.value || '0');
        if (!(n >= 0) || !(v >= 0)) return toast(t('err.invalid_amount'), 'bad');
        try { const b = await api.post('/purchasing/bills', { supplier_id: +sup.value, supplier_invoice_no: no.value, net_p: n, vat_p: v, bill_date: d.value, due_date: due.value || null, note: note.value }); toast(t('common.saved'), 'ok'); close(); await draw(); showBill(b.id); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function showBill(id) {
    const b = await api.get('/purchasing/bills/' + id);
    const actions = [];
    if (b.status !== 'void' && b.due_left_p > 0) actions.push(btn(t('bill.pay'), { small: true, kind: 'primary', onclick: () => { document.querySelector('.modal-bg')?.remove(); pay(b); } }));
    if (b.status !== 'void' && !b.paid_p) actions.push(btn(t('bill.void'), { small: true, kind: 'danger', onclick: async () => {
      if (!await confirmBox(t('bill.voidConfirm'), { danger: true })) return;
      try { await api.post(`/purchasing/bills/${id}/void`); document.querySelector('.modal-bg')?.remove(); draw(); } catch (e) { toast(errMsg(e), 'bad'); } } }));
    modal({
      title: `${b.code} · ${b.supplier_name}`, wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('div', { class: 'muted' }, `${t('bill.supplierInvoice')}: ${b.supplier_invoice_no || '—'}${b.po_code ? ' · ' + b.po_code : ''}`), billPill(b)),
        h('div', { class: 'grid g3' }, h('div', {}, h('div', { class: 'muted small' }, t('pu.net')), money(b.net_p)), h('div', {}, h('div', { class: 'muted small' }, 'VAT'), money(b.vat_p)), h('div', {}, h('div', { class: 'muted small' }, t('pu.total')), h('b', {}, money(b.total_p)))),
        h('div', { class: 'muted' }, `${t('bill.date')}: ${fmtDate(b.bill_date)} · ${t('invoice.due')}: ${fmtDate(b.due_date)} · ${t('invoice.balance')}: ${money(b.due_left_p)}`),
        b.payments.length ? table([{ label: t('ord.code'), render: p => p.code }, { label: t('bill.date'), render: p => fmtDate(p.paid_at) }, { label: t('invoice.method'), render: p => t('pay.' + p.method) },
          { label: t('pu.supplierRef'), render: p => p.reference || '—' }, { label: t('invoice.amount'), render: p => money(p.amount_p), align: 'end' }], b.payments) : null,
        h('div', { class: 'row' }, actions)),
    });
  }

  function pay(b) {
    const amt = h('input', { inputmode: 'decimal', dir: 'ltr', value: (b.due_left_p / 100).toFixed(2) }), m = h('select', {}, METHODS.map(k => h('option', { value: k }, t('pay.' + k))));
    const ref = h('input', {}), d = dateIn(today());
    modal({
      title: `${t('bill.pay')} · ${b.code}`,
      body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('invoice.balance') + ': ' + money(b.due_left_p)), h('label', { class: 'f' }, t('invoice.amount') + ' (£)', amt),
        h('label', { class: 'f' }, t('invoice.method'), m), h('label', { class: 'f' }, t('pu.supplierRef'), ref), h('label', { class: 'f' }, t('bill.date'), d)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const a = poundsToPence(amt.value);
        if (!(a > 0)) return toast(t('err.invalid_amount'), 'bad');
        try { await api.post(`/purchasing/bills/${b.id}/payments`, { amount_p: a, method: m.value, reference: ref.value, paid_at: d.value }); toast(t('common.saved'), 'ok'); close(); await draw(); showBill(b.id); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  // ---------------------------------------------------------------- ageing
  async function ageingTab() {
    const r = await api.get('/purchasing/ageing');
    const cols = ['current', 'd1_30', 'd31_60', 'd61_90', 'd90_plus'];
    clear(body).append(h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('pu.ageingHelp')), h('div', { class: 'card flush' }, r.suppliers.length ? table([
      { label: t('pu.supplier'), render: s => s.supplier_name },
      ...cols.map(k => ({ label: t('ag.' + k), render: s => s[k] ? money(s[k]) : '—', align: 'end', cls: 'num' })),
      { label: t('pu.total'), render: s => h('b', {}, money(s.total_p)), align: 'end', cls: 'num' },
    ], r.suppliers.concat([Object.assign({ supplier_name: t('pu.total') }, r.totals)])) : empty('✓', t('pu.nothingOwed')))));
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('div', {}), canFin ? h('div', { class: 'row' }, btn(t('pu.newSupplier'), { onclick: async () => { await loadRefs(); editSupplier(null); } }),
    btn(t('po.new'), { kind: 'primary', icon: 'plus', onclick: async () => { await loadRefs(); editPO(null); } })) : null), tabs, body));
  await loadRefs();
  await draw();
}
