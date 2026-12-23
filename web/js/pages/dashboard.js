import { t } from '../i18n.js';
import { api } from '../api.js';
import { h, btn, money, table, countdown, fmtDateTime, customerLabel, pill, empty, prodCell, pthumb, pstack } from '../ui.js';

const tile = (label, value, { href, tone = '', sub } = {}) =>
  h(href ? 'a' : 'div', { class: 'tile ' + tone, href }, h('div', { class: 'k' }, label), h('div', { class: 'v num' }, value), sub ? h('div', { class: 's' }, sub) : null);

const handlerRole = r => ['admin', 'accountant'].includes(r);

const ptile = (p, sub, href = '#/catalog') => h('a', { class: 'ptile', href },
  pthumb(p.sku, 'xl'), h('b', { dir: 'ltr' }, p.name), sub != null ? h('span', { class: 'muted num' }, sub) : null);
const strip = (title, tiles) => tiles.length ? h('div', { class: 'stack', style: { gap: '4px' } }, h('h2', {}, title), h('div', { class: 'pstrip' }, tiles)) : null;

// picture strips: on offer, order again, running low, or a taste of each category
async function productStrips(role, d) {
  let products = [];
  try { products = await api.get('/products'); } catch (e) { return []; }
  const out = [], bySku = new Map(products.map(p => [p.sku, p]));
  const offers = products.filter(p => p.price_source && p.price_source !== 'base').slice(0, 14);
  if (offers.length) out.push(strip(t('dash.onOffer'), offers.map(p => ptile(p, money(p.unit_price_p)))));
  if (['customer', 'distributor', 'admin'].includes(role)) {
    try {
      const skus = [];
      for (const o of (await api.get('/reservations')).slice(0, 6)) for (const s of String(o.thumb_skus || '').split(',')) if (s && !skus.includes(s)) skus.push(s);
      const again = skus.map(s => bySku.get(s)).filter(Boolean).slice(0, 14);
      if (again.length) out.push(strip(t('dash.orderAgain'), again.map(p => ptile(p, money(p.unit_price_p)))));
    } catch (e) { /* optional */ }
  }
  if (['warehouse', 'admin'].includes(role) && d.low_stock && d.low_stock.length) {
    out.push(strip(t('dash.runningLow'), d.low_stock.slice(0, 14).map(r => ptile(r, t('inv.available') + ': ' + r.available, '#/inventory?filter=low'))));
  }
  if (!out.length || role === 'accountant') {
    const seen = new Set(), pick = [];
    for (const p of products) if (!seen.has(p.category) && pick.length < 14) { seen.add(p.category); pick.push(p); }
    out.push(strip(t('dash.newItems'), pick.map(p => ptile(p, p.pack_desc || ''))));
  }
  return out.filter(Boolean);
}

export default async function (view, p, ctx) {
  ctx.setTitle(t('nav.dashboard'));
  const { S } = ctx;
  const d = await api.get('/dashboard');
  const role = S.user.role;
  const out = [];

  if (S.user.must_change_password) {
    out.push(h('div', { class: 'notice warn row between' }, t('dash.tempPassword'), btn(t('user.changePassword'), { small: true, onclick: ctx.changePassword })));
  }
  const stockRole = ['admin', 'warehouse'].includes(role);
  // what this role starts most often, one tap away; the first one is the main one
  const go = (label, icon, path) => ({ label, icon, path });
  const quick = { admin: [go(t('nav.neworder'), 'plus', 'new-order'), go(t('inv.receive'), 'inventory', 'inventory?receive=1'), go(t('nav.expenses'), 'expenses', 'expenses')],
    distributor: [go(t('nav.neworder'), 'plus', 'new-order'), go(t('nav.catalog'), 'catalog', 'catalog'), go(t('nav.accounts.distributor'), 'accounts', 'accounts')],
    customer: [go(t('dash.shop'), 'catalog', 'catalog'), go(t('nav.offers'), 'offers', 'offers')],
    warehouse: [go(t('inv.receive'), 'inventory', 'inventory?receive=1'), go(t('nav.warehouseops'), 'warehouseops', 'warehouseops'), go(t('nav.deliveries'), 'deliveries', 'deliveries')],
    accountant: [go(t('dash.collect'), 'invoices', 'invoices?status=open'), go(t('nav.expenses'), 'expenses', 'expenses'), go(t('dash.payBills'), 'purchasing', 'purchasing/bills')],
    driver: [go(t('nav.deliveries.driver'), 'deliveries', 'deliveries'), go(t('nav.fleet.driver'), 'fleet', 'fleet')] }[role];
  out.push(h('div', { class: 'row between' }, h('h2', {}, t('dash.welcome', { name: ['distributor', 'customer'].includes(role) ? S.user.business_name || S.user.name : S.user.name })),
    h('div', { class: 'row quick' }, quick.map((q, i) => btn(q.label, { icon: q.icon, kind: i ? '' : 'primary', onclick: () => ctx.nav(q.path) })))));
  if (role === 'driver') {
    const ds = await api.get('/deliveries/summary');
    out.push(h('div', { class: 'grid g3' }, tile(t('dl.todayOpen'), ds.today_open, { href: '#/deliveries', tone: ds.today_open ? 'warn' : '' }), tile(t('dl.outNow'), ds.out_now, { href: '#/deliveries' }), tile(t('dl.todayDone'), ds.today_done, { tone: 'ok' })));
    try {
      const day = new Date().toISOString().slice(0, 10);
      const stops = (await api.get(`/deliveries?from=${day}&to=${day}`)).filter(s => ['planned', 'out'].includes(s.status)).sort((a, b) => a.seq - b.seq);
      if (stops.length) out.push(h('div', { class: 'stack', style: { gap: '8px' } }, h('h2', {}, t('dl.todayOpen')),
        stops.map(s => h('a', { class: 'card row between', href: '#/deliveries/' + s.id, style: { color: 'inherit' } }, h('div', {}, h('b', {}, `${s.seq}. ${s.customer_name}`), h('div', { class: 'muted small' }, s.ship_to)), pstack(s.thumb_skus)))));
      else out.push(h('div', { class: 'card' }, empty('🚚', t('dl.none'))));
    } catch (e) { /* optional */ }
    view.append(h('div', { class: 'stack' }, out));
    return;
  }

  const tiles = [tile(t('dash.activeOrders'), d.active_orders, { href: '#/orders?status=active' })];
  if (role !== 'customer' && role !== 'accountant') tiles.push(tile(t('dash.backorderUnits'), d.backorder_units, { href: '#/backorders', tone: d.backorder_units ? 'warn' : '', sub: t('dash.lines', { n: d.backorder_lines }) }));
  else {      // customers see their own waiting units; the accountant's dashboard carries the company-wide backorder total
    const w = role === 'customer' ? d.waiting_units : d.backorder_units;
    tiles.push(tile(t('dash.waitingUnits'), w || 0, { href: '#/orders', tone: w ? 'warn' : '' }));
  }
  if (role !== 'warehouse') {
    tiles.push(tile(t('dash.outstanding'), money(d.outstanding_p), { href: '#/invoices?status=open', sub: t('dash.openInvoices', { n: d.open_invoices }) }));
    tiles.push(tile(t('dash.overdue'), money(d.overdue_p), { href: '#/invoices?status=overdue', tone: d.overdue_p ? 'bad' : 'ok' }));
  }
  if (role === 'accountant' && d.payables) {
    tiles.push(tile(t('dash.owedSuppliers'), money(d.payables.owed_p), { href: '#/purchasing/bills', sub: t('dash.billsOpen', { n: d.payables.open_bills }) }));
    tiles.push(tile(t('dash.billsOverdue'), money(d.payables.overdue_p), { href: '#/purchasing/bills', tone: d.payables.overdue_p ? 'bad' : 'ok', sub: t('dash.dueWeek', { amount: money(d.payables.due_week_p) }) }));
  }
  if (role === 'accountant') tiles.push(tile(t('dash.unconfirmed'), d.unconfirmed_prices, { tone: d.unconfirmed_prices ? 'warn' : '', sub: t('dash.unconfirmedHint') }));
  if (d.expenses_pending) tiles.push(tile(t('ex.waiting'), d.expenses_pending, { href: '#/expenses?status=pending', tone: 'warn' }));
  if (stockRole) {
    if (role === 'admin') tiles.push(tile(t('dash.pending'), d.pending_approvals, { href: '#/accounts?tab=pending', tone: d.pending_approvals ? 'warn' : '' }));
    if (d.batches_expiring != null) {
      tiles.push(tile(t('dash.batchesExpiring'), d.batches_expiring, { href: '#/inventory?tab=batches&bf=expiring', tone: d.batches_expiring ? 'warn' : '' }));
      tiles.push(tile(t('dash.batchesExpired'), d.batches_expired, { href: '#/inventory?tab=batches&bf=expired', tone: d.batches_expired ? 'bad' : '' }));
      if (role === 'admin') tiles.push(tile(t('dash.unconfirmed'), d.unconfirmed_prices, { href: '#/pricing', tone: d.unconfirmed_prices ? 'warn' : '', sub: t('dash.unconfirmedHint') }));
    }
    tiles.push(tile(t('dash.outOfStock'), d.stock.out_of_stock, { href: '#/inventory?filter=out', tone: d.stock.out_of_stock ? 'warn' : '', sub: t('dash.ofProducts', { n: d.stock.products }) }));
  } else if (role === 'distributor') {
    tiles.push(tile(t('dash.customers'), d.customers.n, { href: '#/accounts', sub: d.customers.pending ? t('dash.pendingN', { n: d.customers.pending }) : '' }));
  }
  if (role === 'distributor') {
    try { const pr = (await api.get('/profits/me')).summary; tiles.push(tile(t('pr.month'), money(pr.month_p), { href: '#/profits', tone: 'ok', sub: t('pr.available') + ': ' + money(pr.available_p) })); } catch (e) { /* optional */ }
  }
  if (role === 'distributor' || role === 'admin') {
    try { const rq = (await api.get('/order-requests?status=new')).items.length; if (rq) tiles.push(tile(t('req.title'), rq, { href: '#/orders', tone: 'warn' })); } catch (e) { /* optional */ }
  }
  if (stockRole) {
    try { const ds = await api.get('/deliveries/summary'); tiles.push(tile(t('dl.todayOpen'), ds.today_open, { href: '#/deliveries', tone: ds.late ? 'bad' : '', sub: ds.late ? t('dl.lateN', { n: ds.late }) : t('dl.outN', { n: ds.out_now }) })); } catch (e) { /* optional */ }
    try { const fs = await api.get('/fleet/summary'); tiles.push(tile(t('dash.fleetDue'), fs.alerts, { href: '#/fleet/alerts', tone: fs.overdue ? 'bad' : fs.alerts ? 'warn' : '' })); } catch (e) { /* no fleet access */ }
    if (['admin', 'warehouse'].includes(role)) {
      try { const w = await api.get('/warehouse/summary'); tiles.push(tile(t('dash.toPick'), w.pick_open + w.pick_picking + w.pick_to_pack, { href: '#/warehouseops', tone: w.exceptions_open ? 'warn' : '', sub: w.exceptions_open ? t('wo.excN', { n: w.exceptions_open }) : t('wo.unpickedN', { n: w.invoices_unpicked }) })); } catch (e) { /* optional */ }
    }
    if (role !== 'driver') {
      try { const q = await api.get('/quality/summary'); tiles.push(tile(t('dash.quality'), q.nc_open, { href: '#/quality', tone: q.zones_out || q.recalls_active ? 'bad' : q.nc_open || q.zones_stale ? 'warn' : '', sub: q.zones_out ? t('qa.zonesOutN', { n: q.zones_out }) : '' })); } catch (e) { /* optional */ }
    }
    if (['admin', 'accountant'].includes(role)) {
      try { const hs = await api.get('/hr/summary'); if (hs.leave_pending) tiles.push(tile(t('dash.leaveReview'), hs.leave_pending, { href: '#/hr/leave', tone: 'warn' })); } catch (e) { /* optional */ }
    }
    if (['admin', 'warehouse', 'accountant'].includes(role)) {
      try { const ps = await api.get('/production/report?days=30'); if (ps.planned) tiles.push(tile(t('dash.prodPlanned'), ps.planned, { href: '#/production' })); } catch (e) { /* optional */ }
    }
    if (role === 'admin') {
      try { const ws = await api.get('/whatsapp/summary'); if (ws.new) tiles.push(tile(t('dash.waNew'), ws.new, { href: '#/whatsapp', tone: 'warn' })); } catch (e) { /* optional */ }
    }
    if (role === 'admin' || role === 'accountant') {
      try { const cf = await api.get('/cashflow?weeks=13'); if (cf.shortfall) tiles.push(tile(t('dash.cashShort'), t('cf.weekN', { n: cf.first_negative_week + 1 }), { href: '#/cashflow', tone: 'bad', sub: money(cf.lowest.balance_p) })); } catch (e) { /* optional */ }
    }
    if (role !== 'driver' && role !== 'warehouse') {
      try { const ss = await api.get('/support/summary'); const open = handlerRole(role) ? ss.open + ss.pending : ss.open; if (open) tiles.push(tile(t('dash.tickets'), open, { href: '#/support', tone: ss.breached ? 'bad' : '', sub: ss.breached ? t('sup.breached') + ': ' + ss.breached : '' })); } catch (e) { /* optional */ }
    }
    try { const ms = await api.get('/maintenance/summary'); tiles.push(tile(t('dash.jobsOpen'), ms.opened + ms.in_progress, { href: '#/maintenance', tone: ms.overdue ? 'bad' : '', sub: ms.overdue ? t('mt.overdue') + ': ' + ms.overdue : '' })); } catch (e) { /* no maintenance access */ }
  }

  // first what waits for somebody, then the figures; a zero that needs nothing is left out
  const zero = x => ['0', '£0.00'].includes(x.querySelector('.v').textContent);
  const todo = tiles.filter(x => (x.classList.contains('warn') || x.classList.contains('bad')) && !zero(x)), rest = tiles.filter(x => !todo.includes(x) && !zero(x));
  if (todo.length) out.push(h('h2', {}, t('dash.todo')), h('div', { class: 'grid g4' }, todo));
  else if (role !== 'customer') out.push(h('div', { class: 'notice ok' }, t('dash.allClear')));
  if (rest.length) out.push(h('h2', {}, t('dash.figures')), h('div', { class: 'grid g4' }, rest));
  out.push(...await productStrips(role, d));

  if (role !== 'customer' && role !== 'accountant' && d.expiring.length) {
    out.push(h('div', { class: 'card flush' },
      h('div', { style: { padding: '16px 18px 4px' } }, h('h2', {}, t('dash.expiring')), h('div', { class: 'muted small' }, t('dash.expiringHint'))),
      d.expiring.length ? table([
        { label: t('ord.code'), render: r => h('a', { href: '#/orders/' + r.id }, r.code) },
        { label: t('ord.customer'), render: r => customerLabel(r) },
        { label: t('ord.held'), render: r => r.units_held, align: 'end' },
        { label: t('ord.expires'), render: r => { const c = countdown(r.expires_at); return h('span', { class: 'countdown ' + (c.soon ? 'soon' : '') }, c.text, ' ', h('span', { class: 'muted small' }, fmtDateTime(r.expires_at))); } },
      ], d.expiring, { onRow: r => ctx.nav('orders/' + r.id) }) : empty('✓', t('dash.noneExpiring'))));
  }
  view.append(h('div', { class: 'stack' }, out));
}
