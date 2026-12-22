// Customer statement of account: shown in a dialog, printable and downloadable.
import { t } from './i18n.js';
import { api, errMsg } from './api.js';
import { h, btn, table, modal, fmtDate, empty, clear, spinner, money, svg } from './ui.js';

const today = () => new Date().toISOString().slice(0, 10);
const AGE = ['current', 'd1_30', 'd31_60', 'd61_90', 'd90_plus'];

export function statementModal(cid, title) {
  const st = { from: today().slice(0, 4) + '-01-01', to: today() };
  const box = h('div', { class: 'stack' }), links = h('div', { class: 'row' });
  const dateIn = (k) => h('input', { type: 'date', dir: 'ltr', value: st[k], onchange: e => { st[k] = e.target.value; load(); } });
  async function load() {
    clear(box).append(spinner()); clear(links);
    const q = `from=${st.from}&to=${st.to}`;
    links.append(h('a', { class: 'btn', target: '_blank', href: `/api/v1/customers/${cid}/statement?format=html&${q}` }, svg('print'), t('stmt.print')),
      h('a', { class: 'btn', href: `/api/v1/customers/${cid}/statement?format=csv&${q}`, download: '' }, svg('download'), t('stmt.csv')));
    try {
      const s = await api.get(`/customers/${cid}/statement?${q}`);
      clear(box).append(
        h('div', { class: 'row between' }, h('span', {}, t('stmt.opening')), h('b', { class: 'num' }, money(s.opening_p))),
        s.lines.length ? table([
          { label: t('common.date'), render: l => fmtDate(l.date) }, { label: t('stmt.ref'), render: l => l.ref }, { label: t('common.type'), render: l => t('stmt.t_' + l.type) },
          { label: t('stmt.charges'), render: l => l.debit_p ? money(l.debit_p) : '', align: 'end', cls: 'num' }, { label: t('stmt.credits'), render: l => l.credit_p ? money(l.credit_p) : '', align: 'end', cls: 'num' },
          { label: t('stmt.balance'), render: l => money(l.balance_p), align: 'end', cls: 'num' }], s.lines) : empty('🧾', t('stmt.none')),
        h('div', { class: 'row between' }, h('b', {}, t('stmt.closing')), h('b', { class: 'num', style: { fontSize: '18px' } }, money(s.closing_p))),
        h('div', { class: 'grid g3' }, ...AGE.map(k => h('div', { class: 'tile' + (k !== 'current' && s.ageing[k] ? ' warn' : '') }, h('div', { class: 'k' }, t('stmt.age_' + k)), h('div', { class: 'v num' }, money(s.ageing[k]))))));
    } catch (e) { clear(box).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }
  modal({ title: title || t('stmt.title'), wide: true, body: h('div', { class: 'stack' }, h('div', { class: 'row' }, h('label', { class: 'f' }, t('gl.from'), dateIn('from')), h('label', { class: 'f' }, t('gl.to'), dateIn('to')), links), box),
    footer: close => [btn(t('common.close'), { onclick: close })] });
  load();
}
