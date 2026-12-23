// Customer statement of account: shown in a dialog, printable and downloadable.
import { t } from './i18n.js';
import { api, errMsg } from './api.js';
import { h, btn, table, modal, fmtDate, empty, clear, spinner, money, svg } from './ui.js';

const today = () => new Date().toISOString().slice(0, 10);
const AGE = ['current', 'd1_30', 'd31_60', 'd61_90', 'd90_plus'];

const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v));

// Distributor statement: sales at both prices, discounts, and the running profit account
export function distributorStatement(did, title) {
  return dialog(title, q => `/profits/${did}/statement?${q}`, s => { const m = s.totals, n = s.now; return [
    h('div', { class: 'grid g3' }, tile(t('ds.gross'), money(m.gross_p)), tile(t('ds.discounts'), money(m.discount_p)), m.returns_p ? tile(t('ds.returns'), money(m.returns_p)) : null, tile(t('ds.sales'), money(m.sales_p)), tile(t('ds.distValue'), money(m.dist_value_p)), tile(t('ds.profit'), money(m.profit_p), 'ok')),
    h('h3', {}, t('ds.now')), h('div', { class: 'grid g3' }, tile(t('pr.available'), money(n.due_p)), tile(t('pr.pending'), money(n.waiting_p), n.waiting_p ? 'warn' : ''), tile(t('ds.settled'), money(n.settled_p)), tile(t('ds.remaining'), money(n.remaining_p)), tile(t('ds.paidInv'), m.paid_invoices), tile(t('ds.openInv'), `${m.open_invoices} · ${money(m.open_p)}`, m.open_invoices ? 'warn' : '')),
    h('h3', {}, t('ds.account')), h('div', { class: 'row between' }, h('span', {}, t('stmt.opening')), h('b', { class: 'num' }, money(s.opening_p))),
    s.lines.length ? table([{ label: t('common.date'), render: l => fmtDate(l.date) }, { label: t('stmt.ref'), render: l => h('b', {}, l.ref) }, { label: t('common.type'), render: l => t('ds.t_' + l.type) }, { label: t('stmt.invoice'), render: l => l.type === 'profit' ? '—' : l.invoice || '—' },
      { label: t('ds.in'), render: l => l.in_p ? money(l.in_p) : '', align: 'end' }, { label: t('ds.out'), render: l => l.out_p ? money(l.out_p) : '', align: 'end' }, { label: t('stmt.balance'), render: l => money(l.balance_p), align: 'end' }], s.lines) : empty('🧾', t('stmt.none')),
    h('div', { class: 'row between' }, h('b', {}, t('ds.closing')), h('b', { class: 'num', style: { fontSize: '18px' } }, money(s.closing_p)))]; });
}

export function statementModal(cid, title) {
  return dialog(title, q => `/customers/${cid}/statement?${q}`, customerBody);
}

const customerBody = s => [
        h('div', { class: 'row between' }, h('span', {}, t('stmt.opening')), h('b', { class: 'num' }, money(s.opening_p))),
        s.lines.length ? table([
          { label: t('common.date'), render: l => fmtDate(l.date) }, { label: t('stmt.ref'), render: l => h('b', {}, l.ref) }, { label: t('stmt.invoice'), render: l => l.type === 'invoice' ? '—' : l.invoice }, { label: t('common.type'), render: l => t('stmt.t_' + l.type) },
          { label: t('stmt.charges'), render: l => l.debit_p ? money(l.debit_p) : '', align: 'end', cls: 'num' }, { label: t('stmt.credits'), render: l => l.credit_p ? money(l.credit_p) : '', align: 'end', cls: 'num' },
          { label: t('stmt.balance'), render: l => money(l.balance_p), align: 'end', cls: 'num' }], s.lines) : empty('🧾', t('stmt.none')),
        h('div', { class: 'grid g3' }, tile(t('stmt.t_invoices'), money(s.totals.invoices_p)), tile(t('stmt.t_payments'), money(s.totals.payments_p)), tile(t('stmt.overdue'), money(s.overdue_p), s.overdue_p ? 'bad' : '')),
        h('div', { class: 'row between' }, h('b', {}, t('stmt.closing')), h('b', { class: 'num', style: { fontSize: '18px' } }, money(s.closing_p))),
        s.credit_p ? h('div', { class: 'notice warn' }, t('cn.refundDue'), ': ', h('b', {}, money(s.credit_p))) : null,
        h('div', { class: 'grid g3' }, ...AGE.map(k => h('div', { class: 'tile' + (k !== 'current' && s.ageing[k] ? ' warn' : '') }, h('div', { class: 'k' }, t('stmt.age_' + k)), h('div', { class: 'v num' }, money(s.ageing[k])))))];

function dialog(title, url, body) {
  const st = { from: today().slice(0, 4) + '-01-01', to: today() };
  const box = h('div', { class: 'stack' }), links = h('div', { class: 'row' });
  const dateIn = (k) => h('input', { type: 'date', dir: 'ltr', value: st[k], onchange: e => { st[k] = e.target.value; load(); } });
  async function load() {
    clear(box).append(spinner()); clear(links);
    const q = `from=${st.from}&to=${st.to}`;
    links.append(h('a', { class: 'btn', target: '_blank', href: '/api/v1' + url('format=html&' + q) }, svg('print'), t('stmt.print')),
      h('a', { class: 'btn', href: '/api/v1' + url('format=csv&' + q), download: '' }, svg('download'), t('stmt.csv')));
    try {
      clear(box).append(...body(await api.get(url(q))).filter(Boolean));
    } catch (e) { clear(box).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }
  modal({ title: title || t('stmt.title'), wide: true, body: h('div', { class: 'stack' }, h('div', { class: 'row' }, h('label', { class: 'f' }, t('gl.from'), dateIn('from')), h('label', { class: 'f' }, t('gl.to'), dateIn('to')), links), box),
    footer: close => [btn(t('common.close'), { onclick: close })] });
  load();
}
