// − [quantity] + tied to the basket
import { t } from './i18n.js';
import { h, svg } from './ui.js';
import { setQty, qtyOf, stepDown } from './cart.js';

// addButton: while nothing is in the basket a clear "add to basket" button stands in for the stepper
export function stepper(p, onchange, { addButton } = {}) {
  const inp = h('input', { type: 'number', min: 0, max: 9999, inputmode: 'numeric', placeholder: '0', 'aria-label': t('ord.qty') + ' — ' + p.name });
  const el = h('div', { class: 'qty', dir: 'ltr' }, h('button', { type: 'button', 'aria-label': t('cart.less') + ' — ' + p.name, onclick: () => put(stepDown(p)) }, '−'), inp, h('button', { type: 'button', 'aria-label': t('cart.more') + ' — ' + p.name, onclick: () => put(qtyOf(p) + 1) }, '+'));
  const add = addButton ? h('button', { type: 'button', class: 'btn addcart', 'aria-label': t('cart.add') + ' — ' + p.name, onclick: () => { put(p.min_order_qty || 1); inp.focus({ preventScroll: true }); } }, svg('cart'), t('cart.add')) : null;
  const show = () => { const q = qtyOf(p); inp.value = q || ''; el.classList.toggle('on', !!q); if (add) { add.hidden = !!q; el.hidden = !q; } };
  function put(n) { const before = qtyOf(p), after = setQty(p, n); show(); if (onchange && before !== after) onchange(after, before); }
  inp.addEventListener('change', () => put(inp.value));
  inp.addEventListener('focus', () => inp.select());
  show();
  const out = add ? h('div', { class: 'addbox' }, add, el) : el; out.refresh = show;
  return out;
}
