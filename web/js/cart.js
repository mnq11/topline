// The basket: filled from the catalogue, an offer or the camera, kept per user on this device until it becomes an order.
import { api } from './api.js';

const blank = () => ({ customerId: '', items: {}, disc: {}, charges: [], key: null, requestId: null });
let user = null, cart = blank();
const keyOf = id => 'topline-cart-' + id;

export function openCart(account) {
  user = account ? account.id : null; cart = blank();
  if (user) { try { Object.assign(cart, JSON.parse(localStorage.getItem(keyOf(user)) || '{}'), { key: null }); } catch (e) { /* storage blocked: the basket lives until the page closes */ } }
  badge();
  return cart;
}
export function saveCart() {
  if (user) { try { localStorage.setItem(keyOf(user), JSON.stringify(cart)); } catch (e) { /* as above */ } }
  badge();
}
export function emptyCart() { Object.assign(cart, blank()); saveCart(); }
export const cartLines = () => Object.keys(cart.items).length;
function badge() {
  const el = document.getElementById('cartdot'), n = cartLines();
  if (el) { el.textContent = n; el.hidden = !n; }
}
// n is the wanted total; anything below the minimum order becomes the minimum, 0 removes the line
export function setQty(p, n) {
  n = Math.min(Math.max(parseInt(n, 10) || 0, 0), 9999);
  if (n && n < (p.min_order_qty || 1)) n = p.min_order_qty;
  if (n) cart.items[p.id] = n; else { delete cart.items[p.id]; delete cart.disc[p.id]; }
  saveCart();
  return n;
}
export const qtyOf = p => cart.items[p.id] || 0;
export const stepDown = p => { const q = qtyOf(p); return q <= (p.min_order_qty || 1) ? 0 : q - 1; };
export const unitAt = (p, q) => { let price = p.unit_price_p; for (const x of p.tiers || []) if (q >= x.min_qty) price = x.unit_price_p; return price; };
export const cartProducts = role => api.get('/products' + (role !== 'customer' && cart.customerId ? '?for_account_id=' + cart.customerId : ''));
