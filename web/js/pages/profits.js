// Distributor profits: customer price minus the distributor's own price, per invoice. Distributors see their own; the office sees all and records payouts.
import { t } from '../i18n.js';
import { api } from '../api.js';
import { h, btn, money, badge, pill, table, toast, fmtDate, customerLabel, empty } from '../ui.js';
import { formModal } from '../forms.js';

const tile = (k, v, tone, sub) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v), sub ? h('div', { class: 's' }, sub) : null);
const pct = v => v == null ? '—' : v + '%';

export default async function (view, params, ctx) {
  const role = ctx.S.user.role, office = role !== 'distributor';
  ctx.setTitle(t(office ? 'nav.profits' : 'pr.mine'));
  if (office && !params.id) {
    const list = (await api.get('/profits')).items;
    view.append(h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('pr.help')), h('div', { class: 'card flush' }, list.length ? table([
      { label: t('role.distributor'), render: r => h('b', {}, r.name) }, { label: t('pr.sales'), render: r => money(r.sales_p), align: 'end' },
      { label: t('pr.earned'), render: r => h('b', {}, money(r.earned_p)), align: 'end' }, { label: t('pr.pct'), render: r => pct(r.pct), align: 'end' }, { label: t('pr.pending'), render: r => money(r.pending_p), align: 'end' },
      { label: t('pr.paid'), render: r => money(r.paid_p), align: 'end' }, { label: t('pr.available'), render: r => h('b', {}, money(r.available_p)), align: 'end' }], list, { onRow: r => ctx.nav('profits/' + r.id) }) : empty('💷', t('pr.noProfit')))));
    return;
  }
  const d = await api.get('/profits/' + (office ? params.id : 'me')), s = d.summary;
  if (office) ctx.setTitle(d.distributor.name);
  const pay = () => formModal({ title: t('pr.pay') + ' — ' + d.distributor.name, intro: t('pr.available') + ': ' + money(s.available_p), saveLabel: t('pr.pay'), fields: [
    { key: 'amount_p', label: t('invoice.amount') + ' (£)', type: 'money', value: s.available_p }, { key: 'method', label: t('invoice.method'), type: 'select', value: 'bank_transfer', options: ['bank_transfer', 'cash', 'cheque', 'card', 'other'].map(m => ({ value: m, label: t('pay.' + m) })) },
    { key: 'paid_on', label: t('common.date'), type: 'date', value: new Date().toISOString().slice(0, 10) }, { key: 'reference', label: t('invoice.reference') }],
    onSave: async v => { await api.post(`/profits/${d.distributor.id}/payouts`, v); toast(t('common.saved'), 'ok'); ctx.reload(); } });
  view.append(h('div', { class: 'stack' },
    office ? h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav('profits') }), s.available_p > 0 ? btn(t('pr.pay'), { kind: 'primary', icon: 'check', onclick: pay }) : null) : null,
    h('div', { class: 'grid g3' }, tile(t('pr.earned'), money(s.earned_p), 'ok', t('pr.ofSales', { pct: pct(s.pct), sales: money(s.sales_p) })), tile(t('pr.month'), money(s.month_p)),
      tile(t('pr.pending'), money(s.pending_p), s.pending_p ? 'warn' : '', t('pr.pendingHint')), tile(t('pr.available'), money(s.available_p), s.available_p < 0 ? 'bad' : '', t('pr.availableHint')), tile(t('pr.paid'), money(s.paid_p))),
    h('div', { class: 'notice' }, t('pr.help')),
    h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 4px' } }, h('h2', {}, t('pr.byInvoice'))), d.invoices.length ? table([
      { label: t('ord.code'), render: r => h('b', {}, r.code) }, { label: t('ord.customer'), render: customerLabel }, { label: t('common.date'), render: r => fmtDate(r.issue_date) },
      { label: t('pr.sales'), render: r => money(r.goods_p), align: 'end' }, { label: t('pr.profit'), render: r => h('b', {}, money(r.profit_p)), align: 'end' }, { label: t('pr.pct'), render: r => pct(r.pct), align: 'end' },
      { label: t('common.status'), render: r => badge('invoice', r.status) }, { label: t('pr.due'), render: r => r.due_p ? pill(t('pr.waitPay'), 'warn') : pill(t('pr.ready'), 'ok') }], d.invoices, { onRow: r => ctx.nav('invoices/' + r.id) }) : empty('💷', t('pr.noProfit'))),
    d.payouts.length ? h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 4px' } }, h('h2', {}, t('pr.payouts'))), table([
      { label: t('ord.code'), render: r => h('b', {}, r.code) }, { label: t('common.date'), render: r => fmtDate(r.paid_on) }, { label: t('invoice.method'), render: r => t('pay.' + r.method) }, { label: t('invoice.reference'), render: r => r.reference || '—' },
      { label: t('invoice.amount'), render: r => h('b', {}, money(r.amount_p)), align: 'end' }], d.payouts)) : null));
}
