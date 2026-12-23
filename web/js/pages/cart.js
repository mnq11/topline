import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, money, pill, toast, empty, clear, prodCell, badge, confirmBox, svg } from '../ui.js';
import { cartProducts, saveCart, emptyCart, setQty, qtyOf, unitAt } from '../cart.js';
import { vatOf } from '../linecalc.js';
import { stepper } from '../stepper.js';
import { scanProducts } from '../scanner.js';

export default async function (view, params, ctx) {
  const { S } = ctx, cart = S.cart, buyer = S.user.role === 'customer', vatOn = S.settings.vat_registered === '1';
  ctx.setTitle(t('nav.cart'));
  const customers = buyer ? [] : await api.get('/accounts?role=customer&status=active');
  let products = [];
  const box = h('div', {}), note = h('textarea', { rows: 2, maxLength: 500, placeholder: t('cart.notePh') });
  const sel = buyer ? null : h('select', { onchange: e => { cart.customerId = e.target.value; saveCart(); load(); } }, h('option', { value: '' }, t('ord.chooseCustomer')),
    customers.map(c => h('option', { value: c.id, selected: String(c.id) === String(cart.customerId) }, c.business_name || c.name)));

  async function load() { products = await cartProducts(S.user.role); draw(); }

  function draw() {
    clear(box);
    const lines = Object.keys(cart.items).map(id => products.find(p => String(p.id) === id) || { id: +id, missing: true });
    if (!lines.length) { box.append(h('div', { class: 'card' }, empty('🛒', t('cart.empty')), h('div', { class: 'row', style: { justifyContent: 'center' } }, btn(t('nav.catalog'), { kind: 'primary', icon: 'catalog', onclick: () => ctx.nav('catalog') })))); return; }
    const sums = h('div', { class: 'sum num' });
    const total = () => {
      let net = 0, vat = 0;
      for (const p of lines) if (!p.missing) { const n = qtyOf(p) * unitAt(p, qtyOf(p)); net += n; if (vatOn) vat += vatOf(n, p.vat_rate); }
      clear(sums).append(h('div', {}, h('span', {}, t('ord.net')), h('span', {}, money(net))), vatOn ? h('div', {}, h('span', {}, t('ord.vat')), h('span', {}, money(vat))) : '', h('div', { class: 'grand' }, h('span', {}, t('ord.total')), h('span', {}, money(net + vat))));
    };
    const row = p => {
      if (p.missing) return h('div', { class: 'cartrow' }, h('div', { class: 'muted' }, t('cart.gone')), btn(t('common.delete'), { small: true, onclick: () => { setQty(p, 0); draw(); } }));
      const price = h('div', { class: 'num cartsum' });
      const upd = q => { if (!q) return draw(); price.replaceChildren(h('b', {}, money(q * unitAt(p, q))), h('div', { class: 'muted small' }, money(unitAt(p, q)) + ' / ' + t('unit.' + p.sale_unit))); total(); };
      upd(qtyOf(p));
      return h('div', { class: 'cartrow' }, prodCell(p.sku, p.name, p.pack_desc || p.sku, { size: 'lg' }), h('div', {}, badge('avail', p.availability)), stepper(p, upd), price,
        h('button', { class: 'iconbtn', type: 'button', 'aria-label': t('common.delete') + ' — ' + p.name, onclick: () => { setQty(p, 0); draw(); } }, svg('trash')));
    };
    const send = btn(t(buyer ? 'cart.send' : 'cart.checkout'), { kind: 'primary', icon: 'check', onclick: buyer ? request : () => { if (!cart.customerId) { sel.focus(); return toast(t('ord.chooseCustomer'), 'warn'); } ctx.nav('new-order?cart=1'); } });
    box.append(h('div', { class: 'card stack' }, lines.map(row), sums, buyer ? h('label', { class: 'f' }, t('ord.note'), note) : null, buyer ? h('div', { class: 'notice' }, t('cart.sendHelp')) : null,
      h('div', { class: 'row', style: { justifyContent: 'space-between' } }, btn(t('cart.clear'), { onclick: async () => { if (await confirmBox(t('cart.clearAsk'), { danger: true })) { emptyCart(); draw(); } } }), send)));
    total();

    async function request() {
      send.disabled = true;
      try {
        const r = await api.post('/order-requests', { items: Object.entries(cart.items).map(([id, q]) => ({ product_id: +id, qty: q })), note: note.value });
        emptyCart(); toast(t('cart.sent', { code: r.code }), 'ok'); ctx.nav('orders');
      } catch (e) { send.disabled = false; toast(errMsg(e), 'bad'); }
    }
  }

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'row' }, sel ? h('label', { class: 'f grow', style: { minWidth: '200px' } }, t('ord.customer'), sel) : null,
      btn(t('scan.open'), { icon: 'scan', onclick: () => scanProducts(ctx, { onProduct: (p, r) => {
        const full = products.find(x => x.id === p.id); if (!full) throw Object.assign(new Error('x'), { status: 404, code: 'product_unavailable' });
        const n = setQty(full, qtyOf(full) + (r.qty || 1)); draw(); return t('scan.inCart', { n });
      } }) }), btn(t('cart.addMore'), { icon: 'catalog', onclick: () => ctx.nav('catalog') })), box));
  await load();
}
