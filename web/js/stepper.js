// − [quantity] + tied to the basket
import { t } from './i18n.js';
import { h } from './ui.js';
import { setQty, qtyOf, stepDown } from './cart.js';

export function stepper(p, onchange) {
  const inp = h('input', { type: 'number', min: 0, max: 9999, inputmode: 'numeric', placeholder: '0', 'aria-label': t('ord.qty') + ' — ' + p.name });
  const el = h('div', { class: 'qty', dir: 'ltr' }, h('button', { type: 'button', 'aria-label': t('cart.less') + ' — ' + p.name, onclick: () => put(stepDown(p)) }, '−'), inp, h('button', { type: 'button', 'aria-label': t('cart.more') + ' — ' + p.name, onclick: () => put(qtyOf(p) + 1) }, '+'));
  const show = () => { const q = qtyOf(p); inp.value = q || ''; el.classList.toggle('on', !!q); };
  function put(n) { const before = qtyOf(p), after = setQty(p, n); show(); if (onchange && before !== after) onchange(after, before); }
  inp.addEventListener('change', () => put(inp.value));
  inp.addEventListener('focus', () => inp.select());
  show(); el.refresh = show;
  return el;
}
