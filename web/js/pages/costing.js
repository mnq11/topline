// Costing: containers with landed cost (list, editor) and the margins report.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, money, poundsToPence, penceToPounds, pill, table, toast, confirmBox, fmtDate, empty, clear, spinner, prodCell, withPreview } from '../ui.js';

const KINDS = ['freight', 'duty', 'clearance', 'insurance', 'port', 'transport', 'other'];
const FLAG_TONE = { ok: 'ok', low: 'warn', below_cost: 'bad', no_cost: '' };

export default async function (view, params, ctx) {
  if (params.id) return editor(view, params.id, ctx);
  ctx.setTitle(t('nav.costing'));
  const st = { tab: params.query.get('tab') === 'margins' ? 'margins' : 'containers', days: 30, issues: false };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});

  function drawTabs() {
    clear(tabs).append(...['containers', 'margins'].map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('co.tab_' + k))));
  }
  async function draw() {
    drawTabs(); clear(body).append(spinner());
    try { await (st.tab === 'containers' ? containersTab() : marginsTab()); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  async function containersTab() {
    const rows = await api.get('/admin/containers');
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'notice' }, t('co.help')),
      h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('co.code'), render: r => h('b', {}, r.code) },
        { label: t('co.supplier'), render: r => r.supplier || '—' },
        { label: t('co.reference'), render: r => h('span', { dir: 'ltr' }, r.reference || '—') },
        { label: t('co.arrival'), render: r => fmtDate(r.arrival_date) },
        { label: t('co.units'), render: r => r.units, align: 'end' },
        { label: t('co.goods'), render: r => money(r.goods_p), align: 'end' },
        { label: t('co.extra'), render: r => money(r.extra_p), align: 'end' },
        { label: t('co.landed'), render: r => h('b', {}, money(r.goods_p + r.extra_p)), align: 'end' },
        { label: t('co.status'), render: r => pill(t('co.' + r.status), r.status === 'received' ? 'ok' : 'warn') },
      ], rows, { onRow: r => ctx.nav('costing/' + r.id) }) : empty('🚢', t('co.none')))));
  }

  async function marginsTab() {
    const r = await api.get('/admin/costing?days=' + st.days);
    const s = r.summary;
    const tile = (k, v, tone = '', sub) => h('div', { class: 'tile ' + tone }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v), sub ? h('div', { class: 's' }, sub) : null);
    const rows = r.products.filter(p => !st.issues || p.flag !== 'ok');
    const pct = v => v == null ? '—' : v + '%';
    const periods = h('div', { class: 'chips' }, [7, 30, 90, 365].map(d => h('button', { class: 'chip ' + (st.days === d ? 'on' : ''), onclick: () => { st.days = d; draw(); } }, t('co.period', { n: d }))));
    clear(body).append(h('div', { class: 'stack' }, periods,
      h('div', { class: 'grid g4' },
        tile(t('co.revenue'), money(s.revenue_p), '', s.credits_p ? t('co.credits') + ': −' + money(s.credits_p) : ''),
        tile(t('co.cogs'), money(s.cogs_p)),
        tile(t('co.profit'), money(s.gross_profit_p), s.gross_profit_p < 0 ? 'bad' : 'ok'),
        tile(t('co.margin'), pct(s.gross_margin_pct))),
      s.uncosted_lines ? h('div', { class: 'notice warn' }, t('co.uncosted', { n: s.uncosted_lines })) : null,
      h('div', { class: 'row between' }, h('div', { class: 'muted small' }, t('co.threshold', { n: r.min_margin_pct })),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: st.issues, onchange: e => { st.issues = e.target.checked; draw(); } }), t('co.onlyIssues'))),
      h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('inv.sku'), render: p => h('span', { dir: 'ltr' }, p.sku) },
        { label: t('inv.product'), render: p => prodCell(p.sku, p.name, null, { size: 'sm', bold: false }) },
        { label: t('co.cost'), render: p => p.cost_p == null ? '—' : money(p.cost_p), align: 'end' },
        { label: t('co.price'), render: p => money(p.base_price_p), align: 'end' },
        { label: t('co.mCustomer'), render: p => pct(p.margin_pct), align: 'end' },
        { label: t('co.dprice'), render: p => p.dist_price_p == null ? '—' : money(p.dist_price_p), align: 'end' },
        { label: t('co.mDist'), render: p => pct(p.dist_margin_pct), align: 'end' },
        { label: t('common.status'), render: p => pill(t('co.flag_' + p.flag), FLAG_TONE[p.flag]) },
      ], rows) : empty('✓', t('co.noMargins')))));
  }

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'row between' }, h('div', {}), btn(t('co.new'), { kind: 'primary', icon: 'plus', onclick: () => ctx.nav('costing/new') })), tabs, body));
  await draw();
}

async function editor(view, id, ctx) {
  const isNew = id === 'new';
  const [stock, c] = await Promise.all([api.get('/inventory'), isNew ? Promise.resolve(null) : api.get('/admin/containers/' + id)]);
  const locked = !!c && c.status === 'received';
  ctx.setTitle(isNew ? t('co.new') : c.code);

  const products = stock.filter(s => s.active);
  const label = s => `${s.sku} — ${s.name}`;
  const byLabel = new Map(products.map(s => [label(s), s]));
  const byId = new Map(stock.map(s => [s.id, s]));

  const supplier = h('input', { value: c?.supplier || '', disabled: locked });
  const reference = h('input', { value: c?.reference || '', dir: 'ltr', disabled: locked });
  const arrival = h('input', { type: 'date', value: c?.arrival_date || '', dir: 'ltr', disabled: locked });
  const basis = h('select', { disabled: locked }, h('option', { value: 'value' }, t('co.byValue')), h('option', { value: 'qty' }, t('co.byQty')));
  basis.value = c?.alloc_basis || 'value';
  const note = h('input', { value: c?.note || '', disabled: locked });

  const lineBox = h('div', { class: 'stack' }), costBox = h('div', { class: 'stack' });
  const lines = [], costs = [];
  const totals = h('div', { class: 'sum num' });

  const del = (arr, e, getRow) => h('button', { class: 'iconbtn', type: 'button', disabled: locked, 'aria-label': t('common.delete'), onclick: () => { getRow().remove(); arr.splice(arr.indexOf(e), 1); calc(); } }, svg('trash'));

  function addLine(it) {
    const s = it ? byId.get(it.product_id) : null;
    const e = {
      p: h('input', { list: 'cplist', placeholder: t('co.pickProduct'), dir: 'ltr', value: s ? label(s) : '', disabled: locked }),
      q: h('input', { type: 'number', min: 1, dir: 'ltr', value: it ? it.qty : '', disabled: locked }),
      u: h('input', { inputmode: 'decimal', dir: 'ltr', value: it ? penceToPounds(it.unit_cost_p) : '', disabled: locked }),
      b: h('input', { dir: 'ltr', value: it?.batch_no || '', disabled: locked }),
      x: h('input', { type: 'date', dir: 'ltr', value: it?.expiry_date || '', disabled: locked }),
      out: h('div', { class: 'muted small row', style: { gap: '4px 18px' } }),
    };
    const row = h('div', { class: 'card stack', style: { padding: '12px', gap: '8px' } },
      h('div', { class: 'row between' }, h('label', { class: 'f grow' }, t('inv.product'), withPreview(e.p)), del(lines, e, () => row)),
      h('div', { class: 'grid g4' }, h('label', { class: 'f' }, t('ord.qty'), e.q), h('label', { class: 'f' }, t('co.unitCost'), e.u),
        h('label', { class: 'f' }, t('co.batch'), e.b), h('label', { class: 'f' }, t('co.expiry'), e.x)), e.out);
    for (const el of [e.p, e.q, e.u]) el.addEventListener('change', calc);
    lines.push(e); lineBox.append(row);
  }

  function addCost(cs) {
    const e = {
      k: h('select', { disabled: locked }, KINDS.map(k => h('option', { value: k }, t('co.kind_' + k)))),
      a: h('input', { inputmode: 'decimal', dir: 'ltr', value: cs ? penceToPounds(cs.amount_p) : '', disabled: locked }),
      n: h('input', { value: cs?.note || '', disabled: locked }),
    };
    if (cs) e.k.value = cs.kind;
    const row = h('div', { class: 'grid', style: { gridTemplateColumns: '1fr 120px 1fr auto', alignItems: 'end' } },
      h('label', { class: 'f' }, t('common.type'), e.k), h('label', { class: 'f' }, t('co.amount'), e.a), h('label', { class: 'f' }, t('co.note'), e.n), del(costs, e, () => row));
    e.a.addEventListener('change', calc);
    costs.push(e); costBox.append(row);
  }

  // Read the form; returns {error} or the payload. Empty rows are ignored.
  function payload() {
    const items = [];
    for (const e of lines) {
      if (!e.p.value && !e.q.value && !e.u.value) continue;
      const s = byLabel.get(e.p.value), q = +e.q.value, u = e.u.value === '' ? 0 : poundsToPence(e.u.value);
      if (!s || !(q > 0) || !(u >= 0)) return { error: t('co.badLine') };
      items.push({ product_id: s.id, qty: q, unit_cost_p: u, batch_no: e.b.value.trim() || null, expiry_date: e.x.value || null });
    }
    const cs = [];
    for (const e of costs) {
      if (e.a.value === '') continue;
      const a = poundsToPence(e.a.value);
      if (!(a >= 0)) return { error: t('err.invalid_amount') };
      cs.push({ kind: e.k.value, amount_p: a, note: e.n.value.trim() || null });
    }
    return { items, costs: cs, supplier: supplier.value.trim(), reference: reference.value.trim(), arrival_date: arrival.value || null, alloc_basis: basis.value, note: note.value.trim() };
  }

  let calcSeq = 0;
  async function calc() {
    const pl = payload();
    const seq = ++calcSeq;
    if (pl.error || !pl.items.length) { clear(totals); lines.forEach(e => clear(e.out)); return; }
    try {
      const r = await api.post('/admin/containers/preview', pl);
      if (seq !== calcSeq) return;
      const used = lines.filter(e => e.p.value || e.q.value || e.u.value);
      used.forEach((e, i) => {
        const l = r.lines[i], kv = (k, v) => h('span', {}, k, ': ', h('b', { dir: 'ltr' }, v));
        clear(e.out).append(kv(t('co.landedUnit'), money(l.landed_unit_p)), kv(t('co.share'), money(l.alloc_p)), l.uplift_pct != null ? kv(t('co.uplift'), '+' + l.uplift_pct + '%') : null);
      });
      clear(totals).append(h('div', {}, h('span', {}, t('co.units')), h('span', {}, r.units)), h('div', {}, h('span', {}, t('co.goods')), h('span', {}, money(r.goods_p))),
        h('div', {}, h('span', {}, t('co.extra')), h('span', {}, money(r.extra_p))), h('div', { class: 'grand' }, h('span', {}, t('co.landed')), h('span', {}, money(r.landed_p))));
    } catch (e) { if (seq === calcSeq) { clear(totals).append(h('div', { class: 'notice bad' }, errMsg(e))); } }
  }
  for (const el of [basis]) el.addEventListener('change', calc);

  async function save() {
    const pl = payload();
    if (pl.error) return toast(pl.error, 'bad');
    try {
      const r = isNew ? await api.post('/admin/containers', pl) : await api.put('/admin/containers/' + id, pl);
      toast(t('co.saved'), 'ok');
      if (isNew) ctx.nav('costing/' + r.id); else ctx.reload();
    } catch (e) { toast(errMsg(e), 'bad'); }
  }
  async function receive() {
    const pl = payload();
    if (pl.error) return toast(pl.error, 'bad');
    if (!await confirmBox(t('co.receiveConfirm', { code: c ? c.code : '' }), { okLabel: t('co.receiveBtn') })) return;
    try {
      const saved = isNew ? await api.post('/admin/containers', pl) : await api.put('/admin/containers/' + id, pl);
      const r = await api.post(`/admin/containers/${saved.id}/receive`);
      toast(t('co.receivedOk', { code: r.code }), 'ok'); ctx.refreshBadge(); if (isNew) ctx.nav('costing/' + saved.id); else ctx.reload();
    } catch (e) { toast(errMsg(e), 'bad'); }
  }
  async function remove() {
    if (!await confirmBox(t('co.deleteConfirm'), { danger: true })) return;
    try { await api.del('/admin/containers/' + id); ctx.nav('costing'); } catch (e) { toast(errMsg(e), 'bad'); }
  }

  if (c) { c.items.forEach(addLine); c.costs.forEach(addCost); }
  if (!lines.length) { addLine(); addLine(); }
  if (!costs.length && !locked) { addCost(); }

  const dl = h('datalist', { id: 'cplist' }, products.map(s => h('option', { value: label(s) })));
  view.append(h('div', { class: 'stack' }, dl,
    h('div', { class: 'row' }, btn(t('co.back'), { onclick: () => ctx.nav('costing') }),
      c ? h('span', {}, pill(t('co.' + c.status), locked ? 'ok' : 'warn')) : null,
      locked && c.receipt_code ? h('span', { class: 'muted' }, t('co.receipt'), ': ', h('b', {}, c.receipt_code)) : null),
    locked ? h('div', { class: 'notice' }, t('co.locked')) : h('div', { class: 'notice' }, t('co.help'), ' ', t('co.vatNote')),
    h('div', { class: 'card stack' }, h('div', { class: 'grid g2' },
      h('label', { class: 'f' }, t('co.supplier'), supplier), h('label', { class: 'f' }, t('co.reference'), reference),
      h('label', { class: 'f' }, t('co.arrival'), arrival), h('label', { class: 'f' }, t('co.basis'), basis)),
      h('label', { class: 'f' }, t('ord.note'), note)),
    h('div', { class: 'card stack' }, h('h2', {}, t('co.products')), lineBox, locked ? null : btn(t('co.addLine'), { small: true, icon: 'plus', onclick: () => addLine() })),
    h('div', { class: 'card stack' }, h('h2', {}, t('co.costs')), costBox, locked ? null : btn(t('co.addCost'), { small: true, icon: 'plus', onclick: () => addCost() })),
    h('div', { class: 'card' }, h('h2', {}, t('co.totals')), totals),
    locked ? null : h('div', { class: 'row' }, btn(t('co.calc'), { icon: 'refresh', onclick: calc }), btn(t('co.saveDraft'), { kind: 'primary', icon: 'check', onclick: save }),
      btn(t('co.receiveBtn'), { icon: 'inventory', onclick: receive }), !isNew ? btn(t('common.delete'), { kind: 'danger', icon: 'trash', onclick: remove }) : null)));
  await calc();
}
