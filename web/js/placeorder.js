// Turns the basket into an order, and into an invoice when asked. Shared by the basket page and the order page.
import { t } from './i18n.js';
import { api, errMsg } from './api.js';
import { toast, confirmBox } from './ui.js';
import { emptyCart, saveCart } from './cart.js';

export async function placeOrder(ctx, { note = '', invoice = false, override = false } = {}) {
  const { S } = ctx, cart = S.cart;
  cart.key = cart.key || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
  const items = Object.entries(cart.items).map(([id, q]) => ({ product_id: +id, qty: q, disc_kind: cart.disc[id]?.kind, disc_value: cart.disc[id]?.value }));
  if (items.some(i => i.disc_kind == null ? false : !Number.isFinite(i.disc_value)) || Object.values(cart.disc).some(d => Number.isNaN(d))) { toast(t('err.invalid_amount'), 'bad'); return false; }
  try {
    const r = await api.post('/reservations', { customer_id: +cart.customerId, items, charges: cart.charges || [], note, override_credit: override, request_id: cart.requestId || undefined }, { 'Idempotency-Key': cart.key });
    const held = r.order.items.reduce((a, i) => a + i.qty_reserved, 0), wait = r.order.backorders.reduce((a, b) => a + b.qty_needed, 0);
    emptyCart();
    toast(wait ? t('ord.placedPartial', { code: r.order.code, held, wait }) : t('ord.placed', { code: r.order.code, held, days: S.settings.reservation_hold_days }), 'ok');
    ctx.refreshBadge();
    if (invoice) { try { const inv = await api.post(`/reservations/${r.order.id}/convert-to-invoice`); ctx.nav('invoices/' + inv.invoice_id); return true; } catch (e) { toast(errMsg(e), 'bad'); } }
    ctx.nav('orders/' + r.order.id);
    return true;
  } catch (e) {
    if (e.status) cart.key = null;                 // a lost connection keeps the key, so trying again cannot create the order twice
    saveCart();
    if (['credit_limit_exceeded', 'credit_hold'].includes(e.code) && S.user.role === 'admin') {
      if (await confirmBox(errMsg(e) + ' — ' + t('cr.overrideAsk'), { danger: true, okLabel: t('cr.override') })) return placeOrder(ctx, { note, invoice, override: true });
      return false;
    }
    toast(errMsg(e), 'bad');
    return false;
  }
}
