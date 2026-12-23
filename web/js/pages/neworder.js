import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, money, pill, toast, debounce, empty, CAT_EMOJI, catName, clear, spinner, customerLabel, confirmBox, prodCell, pstack } from '../ui.js';
import { saveCart, emptyCart } from '../cart.js';
import { scanProducts } from '../scanner.js';
import { discount, discountInput, chargesEditor, vatOf } from '../linecalc.js';

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.neworder'));
  const { S } = ctx, cart = S.cart, vatOn = S.settings.vat_registered === '1';
  const customers = await api.get('/accounts?role=customer');
  const st = { q: '', cat: 'all', onlyCart: params.query.get('cart') === '1' };
  let products = [], busy = false;
  cart.disc = cart.disc || {};
  // default VAT on delivery follows the goods when they all share one rate
  const goodsRate = () => { const r = [...new Set(Object.keys(cart.items).map(id => products.find(p => String(p.id) === id)).filter(Boolean).map(p => p.vat_rate))]; return r.length === 1 && [0, 5, 20].includes(r[0]) ? r[0] : 20; };
  const charges = chargesEditor(cart.charges, { vatOn, defaultRate: goodsRate, onchange: () => { cart.charges = charges.get() || cart.charges; summary(); } });
  const body = h('div', {}), bar = h('div', { class: 'bar' });
  const unitAt = (p, q) => { let price = p.unit_price_p; for (const x of p.tiers || []) if (q >= x.min_qty) price = x.unit_price_p; return price; };
  const rowFns = [];
  const discOf = (p, q) => { const d = cart.disc[p.id]; return d && Number.isFinite(d.value) ? discount(d, q, q, unitAt(p, q)) : 0; };

  const sel = h('select', { onchange: e => { cart.customerId = e.target.value; load(); } },
    h('option', { value: '' }, t('ord.chooseCustomer')),
    customers.map(c => h('option', { value: c.id, disabled: c.status !== 'active', selected: String(c.id) === String(cart.customerId) },
      (c.business_name || c.name) + (c.status !== 'active' ? ' — ' + t('account.' + c.status) : ''))));
  const note = h('input', { placeholder: t('ord.notePh') });
  const creditBox = h('div', {});
  const search = h('input', { type: 'search', placeholder: t('cat.search'), oninput: debounce(e => { st.q = e.target.value; draw(); }, 120) });

  async function showCredit() {
    clear(creditBox);
    if (!cart.customerId) return;
    try {
      const c = await api.get('/customers/' + cart.customerId + '/credit');
      if (c.credit_hold) creditBox.append(h('div', { class: 'notice bad', style: { marginTop: '10px' } }, t('cr.onHold')));
      else if (c.credit_limit_p) creditBox.append(h('div', { class: 'notice' + (c.available_p < 0 ? ' bad' : c.available_p < c.credit_limit_p * 0.2 ? ' warn' : ''), style: { marginTop: '10px' } },
        t('cr.line', { limit: money(c.credit_limit_p), used: money(c.total_p), avail: money(Math.max(c.available_p, 0)) })));
      if (c.overdue_p) creditBox.append(h('div', { class: 'notice warn', style: { marginTop: '10px' } }, t('cr.overdueLine', { amount: money(c.overdue_p) })));
    } catch (e) { /* the credit hint is optional */ }
  }

  async function load() {
    clear(body); showCredit();
    if (!cart.customerId) { body.append(empty('🧾', t('ord.pickFirst'))); summary(); return; }
    body.append(spinner());
    products = await api.get('/products?for_account_id=' + cart.customerId);
    // drop cart lines that this customer cannot see
    for (const id of Object.keys(cart.items)) if (!products.find(p => String(p.id) === id)) delete cart.items[id];
    draw();
  }

  function draw() {
    clear(body); rowFns.length = 0;
    const q = st.q.trim().toLowerCase();
    const list = products.filter(p => (st.cat === 'all' || p.category === st.cat) && (!st.onlyCart || cart.items[p.id]) &&
      (!q || p.name.toLowerCase().includes(q) || p.sku.toLowerCase().includes(q)));
    const cats = new Map();
    products.forEach(p => { const c = cats.get(p.category) || { n: 0, p }; c.n++; cats.set(p.category, c); });
    body.append(h('div', { class: 'chips', style: { marginBottom: '12px' } },
      h('button', { class: 'chip ' + (st.cat === 'all' ? 'on' : ''), onclick: () => { st.cat = 'all'; draw(); } }, t('common.all')),
      [...cats.entries()].map(([slug, c]) => h('button', { class: 'chip ' + (st.cat === slug ? 'on' : ''), onclick: () => { st.cat = slug; draw(); } }, (CAT_EMOJI[slug] || '') + ' ' + catName(c.p)))));
    if (!list.length) { body.append(empty('🔎', t('common.noResults'))); summary(); return; }
    const tb = h('tbody', {});
    list.forEach(p => tb.append(row(p)));
    body.append(h('div', { class: 'card flush' }, h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl cards' },
      h('thead', {}, h('tr', {}, [t('inv.product'), t('ord.unitPrice'), t('inv.available'), t('ord.qty'), t('ord.lineTotal')].map((l, i) => h('th', { class: i > 0 && i !== 3 ? 'r' : '' }, l)))), tb))));
    summary();
  }

  function row(p) {
    const qty = h('input', { type: 'number', min: 0, value: cart.items[p.id] || '', placeholder: '0', inputmode: 'numeric', 'aria-label': p.name });
    const price = h('span', { class: 'num' }), total = h('span', { class: 'num', style: { fontWeight: 700 } }), flag = h('div', {}), was = h('div', { class: 'muted tiny num' });
    const disc = discountInput(cart.disc[p.id], p.name, d => { if (d) cart.disc[p.id] = d; else delete cart.disc[p.id]; update(); summary(); });
    const tiers = (p.tiers || []).map(x => h('span', { class: 'tier' }, `${x.min_qty}+ → ${money(x.unit_price_p)}`));
    const set = n => { n = Math.max(0, parseInt(n, 10) || 0); if (n) cart.items[p.id] = n; else delete cart.items[p.id]; qty.value = n || ''; update(); summary(); };
    const update = () => {
      const q = cart.items[p.id] || 0, up = unitAt(p, q || 1);
      const off = q ? discOf(p, q) : 0;
      disc.el.hidden = !q;
      price.textContent = money(up); total.textContent = q ? money(q * up - off) : '—'; was.textContent = off ? `${money(q * up)} − ${money(off)}` : '';
      clear(flag);
      if (q && q < (p.min_order_qty || 1)) flag.append(pill(t('ord.minOrder', { n: p.min_order_qty }), 'bad'));
      else if (q && q > p.available) flag.append(pill(p.available > 0 ? t('ord.partial', { held: p.available, wait: q - p.available }) : t('ord.allBackorder', { n: q }), 'warn'));
      else if (q) flag.append(pill(t('ord.willHold', { n: q }), 'ok'));
    };
    qty.addEventListener('input', () => set(qty.value));
    update(); rowFns.push(update);
    return h('tr', {},
      h('td', { 'data-label': t('inv.product') }, prodCell(p.sku, p.name, p.sku + ' · ' + (p.pack_desc || ''), { size: 'lg' })),
      h('td', { 'data-label': t('ord.unitPrice'), class: 'r' }, price, h('div', { class: 'tiers' }, tiers)),
      h('td', { 'data-label': t('inv.available'), class: 'r' }, p.available > 0 ? h('span', { class: 'num' }, p.available) : pill(t('avail.on_request'), 'info')),
      h('td', { 'data-label': t('ord.qty') }, h('div', { class: 'qty' }, h('button', { type: 'button', onclick: () => set((cart.items[p.id] || 0) - 1) }, '−'), qty, h('button', { type: 'button', onclick: () => set((cart.items[p.id] || 0) + 1) }, '+')), disc.el, flag),
      h('td', { 'data-label': t('ord.lineTotal'), class: 'r' }, total, was));
  }

  function totals() {
    let lines = 0, units = 0, held = 0, wait = 0, net = 0, vat = 0, off = 0, extra = 0;
    for (const [id, q] of Object.entries(cart.items)) {
      const p = products.find(x => String(x.id) === id); if (!p) continue;
      lines++; units += q; const h2 = Math.min(q, Math.max(p.available || 0, 0)); held += h2; wait += q - h2;
      const d = discOf(p, q), n = q * unitAt(p, q) - d; net += n; off += d; if (vatOn) vat += Math.floor((n * p.vat_rate + 50) / 100);
    }
    if (lines) for (const c of charges.get() || []) { net += c.amount_p; extra += c.amount_p; if (vatOn) vat += vatOf(c.amount_p, c.vat_rate); }
    return { lines, units, held, wait, net, vat, off, extra };
  }

  function summary() {
    const s = totals(); saveCart(); clear(bar);
    if (!cart.customerId) { bar.hidden = true; return; }
    bar.hidden = false;
    bar.append(...[
      h('div', {}, h('div', { class: 'muted small' }, t('ord.summary')), h('b', {}, t('ord.lines', { n: s.lines })), ' · ', t('ord.units', { n: s.units })),
      s.lines ? pstack(Object.keys(cart.items).map(id => (products.find(x => String(x.id) === id) || {}).sku), s.lines, 5) : null,
      s.held ? pill(t('ord.willHold', { n: s.held }), 'ok') : null, s.wait ? pill(t('ord.willWait', { n: s.wait }), 'warn') : null,
      s.off ? pill(t('disc.label') + ' −' + money(s.off), 'info') : null, s.extra ? pill(t('chg.title') + ' ' + money(s.extra), '') : null,
      h('div', { class: 'grow' }),
      h('div', { class: 'num', style: { textAlign: 'end' } }, vatOn ? h('div', { class: 'muted small' }, t('ord.net'), ' ', money(s.net), ' + ', t('ord.vat'), ' ', money(s.vat)) : null,
        h('b', { style: { fontSize: '20px' } }, money(s.net + s.vat))),
      btn(t('ord.placeInvoice'), { icon: 'invoices', disabled: !s.lines || !s.held || busy, onclick: () => place(false, true) }),
      btn(t('ord.place'), { kind: 'primary', icon: 'check', disabled: !s.lines || busy, onclick: () => place(false) })].filter(Boolean));
  }

  async function place(override = false, invoice = false) {
    if (busy) return; busy = true; summary();
    try {
      cart.key = cart.key || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
      const items = Object.entries(cart.items).map(([id, q]) => ({ product_id: +id, qty: q, disc_kind: cart.disc[id]?.kind, disc_value: cart.disc[id]?.value }));
      const chg = charges.get();
      if (!chg || items.some(i => Number.isNaN(i.disc_value) || (i.disc_kind && i.disc_value == null))) { busy = false; summary(); return toast(t('err.invalid_amount'), 'bad'); }
      const r = await api.post('/reservations', { customer_id: +cart.customerId, items, charges: chg, note: note.value, override_credit: override, request_id: cart.requestId || undefined }, { 'Idempotency-Key': cart.key });
      const held = r.order.items.reduce((a, i) => a + i.qty_reserved, 0), wait = r.order.backorders.reduce((a, b) => a + b.qty_needed, 0);
      emptyCart(); note.value = '';
      toast(wait ? t('ord.placedPartial', { code: r.order.code, held, wait }) : t('ord.placed', { code: r.order.code, held, days: S.settings.reservation_hold_days }), 'ok');
      ctx.refreshBadge();
      if (invoice) { try { const inv = await api.post(`/reservations/${r.order.id}/convert-to-invoice`); return ctx.nav('invoices/' + inv.invoice_id); } catch (e) { toast(errMsg(e), 'bad'); } }
      ctx.nav('orders/' + r.order.id);
    } catch (e) {
      busy = false; summary();
      if (['credit_limit_exceeded', 'credit_hold'].includes(e.code) && S.user.role === 'admin') {
        if (await confirmBox(errMsg(e) + ' — ' + t('cr.overrideAsk'), { danger: true, okLabel: t('cr.override') })) { cart.key = null; return place(true, invoice); }
        return;
      }
      toast(errMsg(e), 'bad');
    }
  }

  function scan() {
    if (!cart.customerId) { sel.focus(); return toast(t('ord.pickFirst'), 'warn'); }
    scanProducts(ctx, { onProduct: (sp, r) => {
      const p = products.find(x => x.id === sp.id); if (!p) throw Object.assign(new Error('x'), { status: 404, code: 'product_unavailable' });
      const n = cart.items[p.id] ? cart.items[p.id] + (r.qty || 1) : Math.max(r.qty || 1, p.min_order_qty || 1); cart.items[p.id] = n; draw(); return t('scan.inCart', { n });
    } });
  }

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'card' }, h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('ord.customer'), sel), h('label', { class: 'f' }, t('ord.note'), note)),
      !customers.length ? h('div', { class: 'notice warn', style: { marginTop: '10px' } }, t('ord.noCustomers'), ' ', h('a', { href: '#/accounts' }, t('nav.accounts'))) : null,
      creditBox,
      h('div', { class: 'notice', style: { marginTop: '10px' } }, t('ord.rule', { days: S.settings.reservation_hold_days }))),
    h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } }, search), btn(t('scan.open'), { icon: 'scan', onclick: scan }),
      h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.onlyCart, onchange: e => { st.onlyCart = e.target.checked; draw(); } }), t('ord.onlyCart'))),
    body, h('div', { class: 'card stack' }, h('h2', {}, t('chg.title')), charges.el)), bar);
  await load();
}
