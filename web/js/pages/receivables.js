// Receivables & sales: credit control, ageing and sales analysis. Admin + accountant.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, fmtDate, empty, clear, spinner, money, svg } from '../ui.js';
import { statementModal } from '../statement.js';

const TABS = ['credit', 'ageing', 'sales'], AGE = ['current', 'd1_30', 'd31_60', 'd61_90', 'd90_plus'], GROUPS = ['product', 'category', 'customer', 'distributor', 'month'];
const today = () => new Date().toISOString().slice(0, 10);

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.receivables'));
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'credit', group: 'product', from: today().slice(0, 4) + '-01-01', to: today(), only: false };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  const dateIn = (k) => h('input', { type: 'date', dir: 'ltr', value: st[k], onchange: e => { st[k] = e.target.value; draw(); } });
  const stmtBtn = r => btn(t('stmt.title'), { small: true, onclick: () => statementModal(r.id, r.name) });

  function drawTabs() { clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('rc.tab_' + k)))); }
  async function draw() {
    drawTabs(); clear(body).append(spinner());
    try { await ({ credit, ageing, sales })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  async function credit() {
    let { customers } = await api.get('/receivables/overview');
    const sum = k => customers.reduce((a, c) => a + c[k], 0);
    if (st.only) customers = customers.filter(c => c.over_limit || c.credit_hold || c.overdue_p > 0);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'grid g3' }, tile(t('rc.outstanding'), money(sum('invoices_p'))), tile(t('rc.overdue'), money(sum('overdue_p')), sum('overdue_p') ? 'bad' : ''), tile(t('rc.openOrders'), money(sum('orders_p')))),
      h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.only, onchange: e => { st.only = e.target.checked; draw(); } }), t('rc.onlyAttention')),
      h('div', { class: 'card flush' }, customers.length ? table([
        { label: t('ord.customer'), render: c => h('b', {}, c.name) },
        { label: t('rc.limit'), render: c => c.credit_limit_p ? money(c.credit_limit_p) : t('rc.noLimit'), align: 'end', cls: 'num' },
        { label: t('rc.outstanding'), render: c => money(c.invoices_p), align: 'end', cls: 'num' },
        { label: t('rc.overdue'), render: c => c.overdue_p ? h('b', { style: { color: 'var(--bad)' } }, money(c.overdue_p)) : '—', align: 'end', cls: 'num' },
        { label: t('rc.openOrders'), render: c => money(c.orders_p), align: 'end', cls: 'num' },
        customers.some(c => c.credit_p) ? { label: t('rc.owed'), render: c => c.credit_p ? money(c.credit_p) : '—', align: 'end', cls: 'num' } : null,
        { label: t('rc.available'), render: c => c.available_p == null ? '—' : h('span', { style: c.available_p < 0 ? { color: 'var(--bad)' } : {} }, money(c.available_p)), align: 'end', cls: 'num' },
        { label: t('common.status'), render: c => c.credit_hold ? pill(t('cr.hold'), 'bad') : c.over_limit ? pill(t('rc.overLimit'), 'bad') : pill(t('rc.ok'), 'ok') },
        { label: '', render: stmtBtn }].filter(Boolean), customers) : empty('✅', t('rc.nothing')))));
  }
  const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v));

  async function ageing() {
    const a = await api.get('/receivables/ageing');
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'grid g3' }, ...AGE.map(k => tile(t('stmt.age_' + k), money(a.totals[k]), k !== 'current' && a.totals[k] ? 'warn' : ''))),
      h('div', { class: 'card flush' }, a.customers.length ? table([{ label: t('ord.customer'), render: c => h('b', {}, c.name) },
        ...AGE.map(k => ({ label: t('stmt.age_' + k), render: c => c[k] ? money(c[k]) : '—', align: 'end', cls: 'num' })),
        { label: t('stmt.balance'), render: c => h('b', {}, money(c.total_p)), align: 'end', cls: 'num' }, { label: '', render: stmtBtn }], a.customers) : empty('✅', t('rc.nothing')))));
  }

  async function sales() {
    const r = await api.get(`/reports/sales?group=${st.group}&from=${st.from}&to=${st.to}`);
    const chips = h('div', { class: 'chips' }, GROUPS.map(g => h('button', { class: 'chip ' + (st.group === g ? 'on' : ''), onclick: () => { st.group = g; draw(); } }, t('rc.g_' + g))));
    const T = r.totals;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, h('label', { class: 'f' }, t('gl.from'), dateIn('from')), h('label', { class: 'f' }, t('gl.to'), dateIn('to')),
        h('a', { class: 'btn', href: `/api/v1/reports/sales?format=csv&group=${st.group}&from=${st.from}&to=${st.to}`, download: '' }, svg('download'), t('stmt.csv'))), chips,
      h('div', { class: 'grid g3' }, tile(t('rc.netSales'), money(T.net_p)), tile(t('rc.margin'), money(T.margin_p)), tile(t('rc.marginPct'), T.margin_pct == null ? '—' : T.margin_pct + '%')),
      T.uncosted ? h('div', { class: 'notice warn' }, t('rc.uncosted', { n: T.uncosted })) : null,
      h('div', { class: 'card flush' }, r.rows.length ? table([{ label: t('rc.g_' + st.group), render: x => x.label || '—' }, { label: t('inv.units'), render: x => x.qty, align: 'end', cls: 'num' },
        { label: t('rc.netSales'), render: x => money(x.net_p), align: 'end', cls: 'num' }, { label: t('rc.cost'), render: x => money(x.cost_p), align: 'end', cls: 'num' },
        { label: t('rc.margin'), render: x => money(x.margin_p), align: 'end', cls: 'num' }, { label: t('rc.marginPct'), render: x => x.margin_pct == null ? '—' : x.margin_pct + '%', align: 'end', cls: 'num' }], r.rows) : empty('📊', t('rc.nothing')))));
  }
  draw();
}
