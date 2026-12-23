// Line discounts and delivery / other charges: the same whole-pence rules as server/linecalc.py, plus the small form controls for them.
import { t } from './i18n.js';
import { h, svg, btn, money, poundsToPence, penceToPounds } from './ui.js';

export const share = (total, part, whole) => whole ? Math.floor((2 * total * part + whole) / (2 * whole)) : 0;
export function discount(d, qty, basis, unit) {
  if (!d || !d.kind || !d.value) return 0;
  const gross = qty * unit;
  const v = d.kind === 'pct' ? Math.floor((gross * d.value + 5000) / 10000) : share(d.value, qty, basis);
  return Math.min(Math.max(v, 0), gross);
}
export const discLabel = i => !i.disc_p ? '—' : `−${money(i.disc_p)}` + (i.disc_kind === 'pct' ? ` (${i.disc_value / 100}%)` : '');
export const vatOf = (net, rate) => Math.floor((net * rate + 50) / 100);

// amount + "% / £" switch. get() -> {kind, value} | null | NaN when the text is not a number
export function discountInput(cur, name, onchange) {
  const inp = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: '0', 'aria-label': t('disc.label') + ' — ' + name,
    value: cur && cur.value ? (cur.kind === 'pct' ? String(cur.value / 100) : penceToPounds(cur.value)) : '' });
  const kind = h('select', { 'aria-label': t('disc.type') + ' — ' + name }, h('option', { value: 'pct' }, '%'), h('option', { value: 'amount' }, '£'));
  kind.value = cur && cur.kind ? cur.kind : 'pct';
  const get = () => {
    if (!inp.value.trim()) return null;
    const v = poundsToPence(inp.value);
    return !(v >= 0) ? NaN : v ? { kind: kind.value, value: v } : null;
  };
  const upd = () => onchange && onchange(get());
  inp.addEventListener('input', upd); kind.addEventListener('change', upd);
  return { el: h('div', { class: 'disc' }, inp, kind), get };
}

// Editable list of charges. get() -> [{kind, description, amount_p, vat_rate}] or null when an amount is not valid.
export function chargesEditor(list, { vatOn, defaultRate = 20, onchange } = {}) {
  const rows = [], box = h('div', { class: 'stack', style: { gap: '8px' } });
  const changed = () => onchange && onchange();
  function add(c = {}) {
    const kind = h('select', {}, ['shipping', 'other'].map(k => h('option', { value: k }, t('chg.' + k))));
    kind.value = c.kind || (rows.some(r => r.kind.value === 'shipping') ? 'other' : 'shipping');
    const desc = h('input', { value: c.description || '', maxLength: 120 });
    const amount = h('input', { inputmode: 'decimal', dir: 'ltr', value: c.amount_p ? penceToPounds(c.amount_p) : '' });
    const vat = h('select', {}, [0, 5, 20].map(v => h('option', { value: v }, v + '%')));
    vat.value = String(c.vat_rate != null ? c.vat_rate : (typeof defaultRate === 'function' ? defaultRate() : defaultRate));
    const e = { kind, desc, amount, vat };
    const row = h('div', { class: 'chgRow' }, h('label', { class: 'f' }, t('common.type'), kind), h('label', { class: 'f' }, t('chg.desc'), desc), h('label', { class: 'f' }, t('chg.amount'), amount),
      vatOn ? h('label', { class: 'f' }, t('ord.vat'), vat) : null,
      h('button', { class: 'iconbtn', type: 'button', 'aria-label': t('common.delete'), onclick: () => { row.remove(); rows.splice(rows.indexOf(e), 1); changed(); } }, svg('trash')));
    amount.addEventListener('input', changed); vat.addEventListener('change', changed); kind.addEventListener('change', changed); desc.addEventListener('input', changed);
    rows.push(e); box.append(row);
  }
  (list || []).forEach(add);
  const get = () => {
    const out = [];
    for (const r of rows) {
      if (!r.amount.value.trim()) continue;
      const p = poundsToPence(r.amount.value);
      if (!(p >= 0)) return null;
      if (p) out.push({ kind: r.kind.value, description: r.desc.value.trim() || null, amount_p: p, vat_rate: +r.vat.value });
    }
    return out;
  };
  return { el: h('div', { class: 'stack', style: { gap: '8px' } }, box, h('div', {}, btn(t('chg.add'), { small: true, icon: 'plus', onclick: () => { add(); changed(); } })), vatOn ? h('div', { class: 'muted small' }, t('chg.vatHelp')) : null), get };
}
