// 13-week cash-flow forecast with manual plan items (rent, loan payments, VAT, expected one-off receipts).
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, confirmBox, fmtDate, empty, clear, spinner, money } from '../ui.js';
import { formModal } from '../forms.js';

const tile = (k, v, tone, sub) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v), sub ? h('div', { class: 'muted small' }, sub) : null);

function chart(weeks) {
  const W = 640, H = 170, pad = 8, vals = weeks.map(w => w.closing_p), lo = Math.min(0, ...vals), hi = Math.max(0, ...vals), span = (hi - lo) || 1;
  const x = i => pad + (W - 2 * pad) * (weeks.length === 1 ? 0.5 : i / (weeks.length - 1)), y = v => pad + (H - 2 * pad) * (1 - (v - lo) / span);
  const NS = 'http://www.w3.org/2000/svg', el = (n, a) => { const e = document.createElementNS(NS, n); Object.entries(a).forEach(([k, v]) => e.setAttribute(k, v)); return e; };
  const s = el('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': t('cf.chart') });
  s.append(el('line', { x1: pad, x2: W - pad, y1: y(0), y2: y(0), stroke: 'currentColor', 'stroke-opacity': '.3', 'stroke-dasharray': '4 4' }));
  s.append(el('polyline', { points: weeks.map((w, i) => `${x(i)},${y(w.closing_p)}`).join(' '), fill: 'none', stroke: 'var(--brand, #0b7a3b)', 'stroke-width': 2.5 }));
  weeks.forEach((w, i) => s.append(el('circle', { cx: x(i), cy: y(w.closing_p), r: 3.5, fill: w.closing_p < 0 ? '#c0392b' : 'var(--brand, #0b7a3b)' })));
  return s;
}

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.cashflow'));
  const st = { weeks: 13, opening: '' };
  const top = h('div', {}), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    clear(body).append(spinner());
    try {
      const qs = `?weeks=${st.weeks}` + (st.opening !== '' ? '&opening=' + Math.round(parseFloat(st.opening) * 100) : '');
      const [f, plan] = await Promise.all([api.get('/cashflow' + qs), api.get('/cashflow/items')]);
      const tot = k => f.weeks.reduce((a, w) => a + w[k], 0);
      const opening = h('input', { type: 'number', step: '0.01', value: st.opening, placeholder: (f.opening_p / 100).toFixed(2), style: { width: '9rem' }, 'aria-label': t('cf.opening') });
      clear(body).append(h('div', { class: 'stack' },
        f.shortfall ? h('div', { class: 'notice bad' }, t('cf.shortfall', { week: f.first_negative_week + 1 })) : null,
        h('div', { class: 'grid g3' }, tile(t('cf.opening'), money(f.opening_p), '', f.opening_from_ledger ? t('cf.fromLedger') : t('cf.manual')),
          tile(t('cf.closing'), money(f.closing_p), f.closing_p < 0 ? 'bad' : 'ok'), tile(t('cf.lowest'), money(f.lowest.balance_p), f.lowest.balance_p < 0 ? 'bad' : '', t('cf.weekN', { n: (f.lowest.index || 0) + 1 })),
          tile(t('cf.receipts'), money(tot('in_p')), '', f.overdue_receivable_p ? t('cf.overdueIn', { v: money(f.overdue_receivable_p) }) : ''),
          tile(t('cf.payments'), money(tot('out_p')), '', f.overdue_payable_p ? t('cf.overdueOut', { v: money(f.overdue_payable_p) }) : ''), tile(t('cf.payroll'), money(f.monthly_payroll_p) + ' / ' + t('crm.month'))),
        h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '8px' } },
          h('label', { class: 'row', style: { gap: '6px' } }, t('cf.opening'), opening),
          h('select', { style: { width: 'auto' }, 'aria-label': t('cf.horizon'), onchange: e => { st.weeks = +e.target.value; st.opening = opening.value; draw(); } }, [4, 8, 13, 26].map(n => h('option', { value: n, selected: n === st.weeks }, t('cf.nWeeks', { n })))),
          btn(t('cf.recalc'), { onclick: () => { st.opening = opening.value; draw(); } }),
          h('a', { class: 'btn', href: '/api/v1/cashflow/csv' + qs, download: '' }, 'CSV')),
        h('div', { class: 'card', style: { padding: '10px 12px' } }, chart(f.weeks)),
        h('div', { class: 'card flush' }, table([
          { label: t('cf.week'), render: w => h('div', {}, h('b', {}, w.index + 1), h('div', { class: 'muted small' }, fmtDate(w.from))) },
          { label: t('cf.receipts'), render: w => money(w.in_p), align: 'end', cls: 'num' }, { label: t('cf.bills'), render: w => money(w.bills_p), align: 'end', cls: 'num' },
          { label: t('cf.salaries'), render: w => money(w.payroll_p), align: 'end', cls: 'num' }, { label: t('cf.otherOut'), render: w => money(w.other_out_p), align: 'end', cls: 'num' },
          { label: t('cf.closing'), render: w => h('b', { class: w.closing_p < 0 ? 'bad' : '' }, money(w.closing_p)), align: 'end', cls: 'num' }], f.weeks)),
        h('div', { class: 'muted small' }, t('cf.assumptions')),
        h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, t('cf.plan')), btn(t('cf.addItem'), { kind: 'primary', icon: 'plus', onclick: () => itemForm() })),
        plan.items.length ? h('div', { class: 'card flush' }, table([
          { label: t('cf.item'), render: i => h('div', { class: i.active ? '' : 'muted' }, h('b', {}, i.label), i.note ? h('div', { class: 'muted small' }, i.note) : null) },
          { label: t('common.date'), render: i => fmtDate(i.plan_date) }, { label: t('cf.repeat'), render: i => t('cf.rep_' + i.repeat) },
          { label: t('cf.direction'), render: i => pill(t('cf.dir_' + i.direction), i.direction === 'in' ? 'ok' : 'warn') },
          { label: t('invoice.amount'), render: i => money(i.amount_p), align: 'end', cls: 'num' }], plan.items, { onRow: i => itemForm(i) })) : empty('📅', t('cf.noPlan'))));
    } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  function itemForm(i) {
    formModal({ title: i ? i.label : t('cf.addItem'), fields: [
      { key: 'label', label: t('cf.item'), value: i && i.label, required: true }, { key: 'direction', label: t('cf.direction'), type: 'select', value: i ? i.direction : 'out', options: ['out', 'in'].map(v => ({ value: v, label: t('cf.dir_' + v) })) },
      { key: 'amount_p', label: t('invoice.amount'), type: 'money', value: i && i.amount_p }, { key: 'plan_date', label: t('common.date'), type: 'date', value: i && i.plan_date, required: true },
      { key: 'repeat', label: t('cf.repeat'), type: 'select', value: i ? i.repeat : 'none', options: ['none', 'weekly', 'monthly'].map(v => ({ value: v, label: t('cf.rep_' + v) })) },
      { key: 'active', label: t('cf.active'), type: 'checkbox', value: i ? !!i.active : true }, { key: 'note', label: t('ord.note'), value: i && i.note, span: true }],
    extra: i ? btn(t('common.delete'), { onclick: async () => { if (await confirmBox(i.label, { danger: true, okLabel: t('common.delete') })) { await api.del('/cashflow/items/' + i.id); toast(t('common.saved'), 'ok'); closeModals(); draw(); } } }) : null,
    onSave: async d => { if (i) await api.put('/cashflow/items/' + i.id, d); else await api.post('/cashflow/items', d); toast(t('common.saved'), 'ok'); closeModals(); draw(); } });
  }

  await draw();
}
