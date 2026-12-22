// Accounting: overview, statements, VAT return, ledger, journals, bank reconciliation, chart of accounts. Admin + accountant only.
import { t, getLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, empty, clear, spinner, money, poundsToPence, svg } from '../ui.js';

const TABS = ['overview', 'reports', 'vat', 'ledger', 'journal', 'bank', 'chart'];
const today = () => new Date().toISOString().slice(0, 10);
const yearStart = () => today().slice(0, 4) + '-01-01';
const aName = a => getLang() === 'ar' ? (a.name_ar || a.name_en) : a.name_en;
const TYPES = ['asset', 'liability', 'equity', 'income', 'expense'];

export default async function (view, params, ctx) {
  const isAdmin = ctx.S.user.role === 'admin';
  ctx.setTitle(t('nav.accounting'));
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'overview', from: yearStart(), to: today(), asOf: today(), ledger: '1100', bank: 'unmatched' };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  let chart = [];

  const dateIn = (v, on) => h('input', { type: 'date', dir: 'ltr', value: v, onchange: e => on(e.target.value) });
  const acctSel = (sel, on, only) => h('select', { onchange: e => on && on(e.target.value) },
    chart.filter(a => a.active && (!only || only.includes(a.type))).map(a => h('option', { value: a.code, selected: a.code === sel }, `${a.code} · ${aName(a)}`)));
  const dl = (href, label) => h('a', { class: 'btn', href: '/api/v1' + href, download: '' }, svg('download'), label);
  const stat = (label, value, tone) => h('div', { class: 'tile' + (tone ? ' ' + tone : '') }, h('div', { class: 'k' }, label), h('div', { class: 'v num' }, value));
  const sumRow = (label, amount, strong) => h('div', { class: 'row between', style: strong ? { fontWeight: '700', borderTop: '1px solid var(--line)', paddingTop: '6px' } : {} }, h('span', {}, label), h('span', { class: 'num', dir: 'ltr' }, money(amount)));
  const section = (title, rows, total, totalLabel) => h('div', { class: 'card stack' }, h('h3', {}, title),
    ...(rows.length ? rows.map(r => sumRow(`${r.code} · ${aName(r)}`, r.amount_p)) : [h('div', { class: 'muted' }, t('gl.none'))]), sumRow(totalLabel, total, true));

  async function loadChart() { chart = (await api.get('/accounting/chart')).accounts; }
  function drawTabs() {
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('gl.tab_' + k))));
  }
  async function draw() {
    drawTabs(); clear(body).append(spinner());
    try {
      if (!chart.length) await loadChart();
      await ({ overview, reports, vat, ledger, journal, bank, chart: chartTab })[st.tab]();
    } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }
  const act = async (fn, okMsg) => { try { await fn(); if (okMsg) toast(okMsg); return true; } catch (e) { toast(errMsg(e), 'bad'); return false; } };

  // ---------------------------------------------------------------- overview
  async function overview() {
    const o = await api.get('/accounting/overview');
    if (!o.enabled) {
      return clear(body).append(h('div', { class: 'card stack' }, h('h3', {}, t('gl.notStarted')), h('p', { class: 'muted' }, t('gl.notStartedHelp')),
        isAdmin ? btn(t('gl.startBooks'), { kind: 'primary', onclick: () => act(async () => { await api.post('/accounting/start'); chart = []; await draw(); }) }) : null));
    }
    const p = o.profit_ytd, b = o.bank;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'grid g3' }, stat(t('gl.income'), money(p.total_income_p)), stat(t('gl.grossProfit'), money(p.gross_profit_p) + (p.gross_margin_pct != null ? ` · ${p.gross_margin_pct}%` : '')),
        stat(t('gl.expenses'), money(p.total_expenses_p)), stat(t('gl.netProfit'), money(p.net_profit_p), p.net_profit_p < 0 ? 'bad' : 'ok'),
        stat(t('gl.bankLedger'), money(b.ledger_balance_p)), stat(t('gl.bankUnmatched'), String(b.unmatched), b.unmatched ? 'warn' : '')),
      h('div', { class: 'card stack' },
        h('div', { class: 'row between' }, h('span', {}, t('gl.booksSince')), h('b', {}, fmtDate(o.start))),
        h('div', { class: 'row between' }, h('span', {}, t('gl.trialCheck')), o.trial_balanced ? pill(t('gl.balanced'), 'ok') : pill(t('gl.unbalanced'), 'bad')),
        h('div', { class: 'row between' }, h('span', {}, t('gl.lockedUntil')), h('span', {}, o.locked_until ? fmtDate(o.locked_until) : '—'),
          isAdmin ? btn(t('gl.setLock'), { small: true, onclick: () => lockModal(o.locked_until) }) : null)),
      h('p', { class: 'muted' }, t('gl.autoNote'))));
  }
  function lockModal(cur) {
    const d = dateIn(cur || '', () => {});
    modal({ title: t('gl.setLock'), body: h('div', { class: 'stack' }, h('p', { class: 'muted' }, t('gl.lockHelp')), h('label', { class: 'f' }, t('gl.lockDate'), d)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => { if (await act(() => api.put('/accounting/lock', { date: d.value || '' }), t('common.saved'))) { close(); draw(); } } })] });
  }

  // ---------------------------------------------------------------- reports
  async function reports() {
    const [pl, bs, tb] = await Promise.all([api.get(`/accounting/profit-loss?from=${st.from}&to=${st.to}`), api.get(`/accounting/balance-sheet?as_of=${st.to}`), api.get(`/accounting/trial-balance?as_of=${st.to}`)]);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, h('label', { class: 'f' }, t('gl.from'), dateIn(st.from, v => { st.from = v; draw(); })), h('label', { class: 'f' }, t('gl.to'), dateIn(st.to, v => { st.to = v; draw(); })),
        dl(`/accounting/trial-balance?format=csv&as_of=${st.to}`, t('gl.csvTrial')), dl(`/accounting/journal?format=csv&from=${st.from}&to=${st.to}`, t('gl.csvJournal'))),
      h('h2', {}, t('gl.pl')),
      h('div', { class: 'grid g2' }, section(t('gl.income'), pl.income, pl.total_income_p, t('gl.totalIncome')), section(t('gl.expenses'), pl.expenses, pl.total_expenses_p, t('gl.totalExpenses'))),
      h('div', { class: 'card' }, sumRow(t('gl.grossProfit'), pl.gross_profit_p), sumRow(t('gl.netProfit'), pl.net_profit_p, true)),
      h('h2', {}, t('gl.bs')),
      h('div', { class: 'grid g2' },
        h('div', { class: 'stack' }, section(t('gl.assets'), bs.assets, bs.total_assets_p, t('gl.totalAssets'))),
        h('div', { class: 'stack' }, section(t('gl.liabilities'), bs.liabilities, bs.total_liabilities_p, t('gl.totalLiabilities')),
          section(t('gl.equity'), [...bs.equity, { code: '', name_en: t('gl.currentEarnings'), name_ar: t('gl.currentEarnings'), amount_p: bs.current_earnings_p }], bs.total_equity_p, t('gl.totalEquity')))),
      h('div', { class: 'row between' }, bs.balanced ? pill(t('gl.balanced'), 'ok') : pill(t('gl.unbalanced'), 'bad')),
      h('h2', {}, t('gl.tb')),
      h('div', { class: 'card flush' }, table([
        { label: t('gl.code'), render: r => r.code }, { label: t('gl.account'), render: r => aName(r) },
        { label: t('gl.debit'), render: r => r.balance_debit_p ? money(r.balance_debit_p) : '', align: 'end', cls: 'num' },
        { label: t('gl.credit'), render: r => r.balance_credit_p ? money(r.balance_credit_p) : '', align: 'end', cls: 'num' }], tb.accounts, { onRow: r => { st.ledger = r.code; st.tab = 'ledger'; draw(); } })),
      h('div', { class: 'card' }, sumRow(t('gl.debit'), tb.total_debit_p), sumRow(t('gl.credit'), tb.total_credit_p))));
  }

  // ---------------------------------------------------------------- VAT return
  async function vat() {
    const v = await api.get(`/accounting/vat-return?from=${st.from}&to=${st.to}`);
    const B = v.boxes, row = (n, label, val, money_ = true) => h('tr', {}, h('td', { class: 'num' }, n), h('td', {}, label), h('td', { class: 'r num', dir: 'ltr' }, money_ ? money(val) : val));
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, h('label', { class: 'f' }, t('gl.from'), dateIn(st.from, x => { st.from = x; draw(); })), h('label', { class: 'f' }, t('gl.to'), dateIn(st.to, x => { st.to = x; draw(); }))),
      h('div', { class: 'card flush' }, h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' }, h('tbody', {},
        row(1, t('gl.vat1'), B.box1), row(2, t('gl.vat2'), B.box2), row(3, t('gl.vat3'), B.box3), row(4, t('gl.vat4'), B.box4),
        row(5, B.box5 >= 0 ? t('gl.vat5pay') : t('gl.vat5refund'), Math.abs(B.box5)), row(6, t('gl.vat6'), B.box6), row(7, t('gl.vat7'), B.box7), row(8, t('gl.vat8'), B.box8), row(9, t('gl.vat9'), B.box9))))),
      h('p', { class: 'muted' }, t('gl.vatNote'))));
  }

  // ---------------------------------------------------------------- ledger
  async function ledger() {
    const g = await api.get(`/accounting/ledger/${st.ledger}?from=${st.from}&to=${st.to}`);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, h('label', { class: 'f' }, t('gl.account'), acctSel(st.ledger, v => { st.ledger = v; draw(); })),
        h('label', { class: 'f' }, t('gl.from'), dateIn(st.from, v => { st.from = v; draw(); })), h('label', { class: 'f' }, t('gl.to'), dateIn(st.to, v => { st.to = v; draw(); }))),
      h('div', { class: 'card' }, sumRow(t('gl.opening'), g.opening_p), sumRow(t('gl.closing'), g.closing_p, true)),
      h('div', { class: 'card flush' }, g.lines.length ? table([
        { label: t('common.date'), render: r => fmtDate(r.entry_date) }, { label: t('gl.entry'), render: r => r.code }, { label: t('gl.memo'), render: r => r.memo || '' },
        { label: t('gl.debit'), render: r => r.debit_p ? money(r.debit_p) : '', align: 'end', cls: 'num' }, { label: t('gl.credit'), render: r => r.credit_p ? money(r.credit_p) : '', align: 'end', cls: 'num' },
        { label: t('gl.balance'), render: r => money(r.balance_p), align: 'end', cls: 'num' }], g.lines, { onRow: r => showEntry(r.entry_id) }) : empty('📒', t('gl.none')))));
  }

  // ---------------------------------------------------------------- journal
  async function showEntry(id) {
    const e = await api.get('/accounting/journal/' + id);
    const canReverse = e.kind === 'manual' && !e.source_type;
    modal({ title: `${e.code} · ${fmtDate(e.entry_date)}`, wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, e.memo || ''), pill(t('gl.kind_' + e.kind)),
        table([{ label: t('gl.account'), render: l => `${l.code} · ${aName(l)}` }, { label: t('gl.debit'), render: l => l.debit_p ? money(l.debit_p) : '', align: 'end', cls: 'num' },
          { label: t('gl.credit'), render: l => l.credit_p ? money(l.credit_p) : '', align: 'end', cls: 'num' }], e.lines)),
      footer: close => [canReverse ? btn(t('gl.reverse'), { kind: 'danger', onclick: async () => { if (!await confirmBox(t('gl.reverseConfirm'), { danger: true })) return; if (await act(() => api.post(`/accounting/journal/${id}/reverse`, {}), t('gl.reversed'))) { close(); draw(); } } }) : null, btn(t('common.close'), { onclick: close })] });
  }
  async function journal() {
    const { entries } = await api.get(`/accounting/journal?from=${st.from}&to=${st.to}`);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, h('label', { class: 'f' }, t('gl.from'), dateIn(st.from, v => { st.from = v; draw(); })), h('label', { class: 'f' }, t('gl.to'), dateIn(st.to, v => { st.to = v; draw(); })),
        btn(t('gl.newJournal'), { kind: 'primary', icon: 'plus', onclick: newJournal }), dl(`/accounting/journal?format=csv&from=${st.from}&to=${st.to}`, t('gl.csvJournal'))),
      h('div', { class: 'card flush' }, entries.length ? table([
        { label: t('gl.entry'), render: r => r.code }, { label: t('common.date'), render: r => fmtDate(r.entry_date) }, { label: t('gl.memo'), render: r => r.memo || '' },
        { label: t('gl.type'), render: r => pill(t('gl.kind_' + r.kind), r.reversed_by ? 'bad' : '') }, { label: t('gl.amount'), render: r => money(r.amount_p), align: 'end', cls: 'num' }], entries, { onRow: r => showEntry(r.id) }) : empty('📒', t('gl.none')))));
  }
  function newJournal() {
    const date = dateIn(today(), () => {}), memo = h('input', { placeholder: t('gl.memo') }), box = h('div', { class: 'stack' }), refs = [], diff = h('div', { class: 'muted' });
    const recalc = () => { const d = refs.reduce((s, r) => s + (poundsToPence(r.d.value) || 0), 0), c = refs.reduce((s, r) => s + (poundsToPence(r.c.value) || 0), 0); diff.textContent = `${t('gl.debit')} ${money(d)} · ${t('gl.credit')} ${money(c)}` + (d === c && d > 0 ? ' ✓' : ` · ${t('gl.difference')} ${money(Math.abs(d - c))}`); };
    const add = () => {
      const a = acctSel('', null), d = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: t('gl.debit'), oninput: recalc }), c = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: t('gl.credit'), oninput: recalc });
      const row = h('div', { class: 'grid', style: { gridTemplateColumns: '1fr 110px 110px auto', alignItems: 'end' } }, h('label', { class: 'f' }, t('gl.account'), a), h('label', { class: 'f' }, t('gl.debit'), d), h('label', { class: 'f' }, t('gl.credit'), c),
        h('button', { class: 'iconbtn', type: 'button', onclick: () => { row.remove(); refs.splice(refs.indexOf(e), 1); recalc(); } }, '×'));
      const e = { a, d, c }; refs.push(e); box.append(row);
    };
    add(); add();
    modal({ title: t('gl.newJournal'), wide: true, body: h('div', { class: 'stack' }, h('label', { class: 'f' }, t('common.date'), date), h('label', { class: 'f' }, t('gl.memo'), memo), box, btn(t('inv.addLine'), { small: true, icon: 'plus', onclick: add }), diff),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const lines = refs.map(r => ({ code: r.a.value, debit_p: poundsToPence(r.d.value) || 0, credit_p: poundsToPence(r.c.value) || 0 })).filter(l => l.debit_p || l.credit_p);
        if (await act(() => api.post('/accounting/journal', { entry_date: date.value, memo: memo.value, lines }), t('common.saved'))) { close(); draw(); } } })] });
  }

  // ---------------------------------------------------------------- bank
  async function bank() {
    const r = await api.get('/accounting/bank?status=' + st.bank);
    const chips = h('div', { class: 'chips' }, ['unmatched', 'matched', 'all'].map(k => h('button', { class: 'chip ' + (st.bank === k ? 'on' : ''), onclick: () => { st.bank = k; draw(); } }, t('gl.bank_' + k))));
    const file = h('input', { type: 'file', accept: '.csv,text/csv', hidden: true, onchange: async e => {
      const f = e.target.files[0]; if (!f) return;
      const res = await act(async () => { const x = await api.post('/accounting/bank/import', { csv: await f.text() }); toast(t('gl.imported', { n: x.added, s: x.skipped })); });
      if (res) draw();
    } });
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, stat(t('gl.bankLedger'), money(r.summary.ledger_balance_p)), stat(t('gl.statementTotal'), money(r.summary.statement_total_p)), stat(t('gl.bankUnmatched'), String(r.summary.unmatched)),
        btn(t('gl.importCsv'), { icon: 'upload', onclick: () => file.click() }), btn(t('gl.autoMatch'), { onclick: async () => { if (await act(async () => { const x = await api.post('/accounting/bank/auto-match', {}); toast(t('gl.matchedN', { n: x.matched })); })) draw(); } }), file),
      h('p', { class: 'muted' }, t('gl.bankHelp')), chips,
      h('div', { class: 'card flush' }, r.lines.length ? table([
        { label: t('common.date'), render: l => fmtDate(l.line_date) }, { label: t('gl.memo'), render: l => l.description || '' },
        { label: t('gl.amount'), render: l => h('span', { style: l.amount_p < 0 ? { color: 'var(--bad)' } : {} }, money(l.amount_p)), align: 'end', cls: 'num' },
        { label: t('common.status'), render: l => l.match_type ? pill(t('gl.m_' + l.match_type), 'ok') : pill(t('gl.bank_unmatched'), 'warn') },
        { label: '', render: l => l.match_type ? (l.match_type === 'journal' ? '' : btn(t('gl.unmatch'), { small: true, onclick: async () => { if (await act(() => api.post(`/accounting/bank/${l.id}/unmatch`, {}))) draw(); } })) : h('div', { class: 'row' },
          ...l.candidates.map(c => btn(`${c.ref} · ${c.party}`, { small: true, onclick: async () => { if (await act(() => api.post(`/accounting/bank/${l.id}/match`, { type: c.type, id: c.id }), t('gl.matched'))) draw(); } })),
          btn(t('gl.postToLedger'), { small: true, onclick: () => postLine(l) })) }], r.lines) : empty('🏦', t('gl.none')))));
  }
  function postLine(l) {
    const sel = acctSel(l.amount_p < 0 ? '5600' : '4900', null, l.amount_p < 0 ? ['expense', 'liability', 'equity', 'asset'] : ['income', 'liability', 'equity', 'asset']);
    modal({ title: t('gl.postToLedger'), body: h('div', { class: 'stack' }, h('p', {}, `${fmtDate(l.line_date)} · ${l.description || ''} · ${money(l.amount_p)}`), h('label', { class: 'f' }, t('gl.account'), sel)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => { if (await act(() => api.post(`/accounting/bank/${l.id}/post`, { code: sel.value }), t('common.saved'))) { close(); draw(); } } })] });
  }

  // ---------------------------------------------------------------- chart of accounts
  async function chartTab() {
    await loadChart();
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card row' }, btn(t('gl.newAccount'), { kind: 'primary', icon: 'plus', onclick: () => accountModal() })),
      h('div', { class: 'card flush' }, table([
        { label: t('gl.code'), render: a => a.code }, { label: t('gl.account'), render: a => aName(a) }, { label: t('gl.type'), render: a => t('gl.t_' + a.type) },
        { label: t('common.status'), render: a => a.active ? pill(t('common.active'), 'ok') : pill(t('common.inactive'), '') }], chart, { onRow: a => accountModal(a) }))));
  }
  function accountModal(a) {
    const code = h('input', { dir: 'ltr', maxlength: 4, value: a ? a.code : '', disabled: !!a }), en = h('input', { value: a ? a.name_en : '' }), ar = h('input', { value: a ? a.name_ar : '' });
    const type = h('select', { disabled: !!a }, TYPES.map(k => h('option', { value: k, selected: a && a.type === k }, t('gl.t_' + k)))), active = h('input', { type: 'checkbox', checked: a ? !!a.active : true, disabled: !!(a && a.system) });
    modal({ title: a ? `${a.code} · ${aName(a)}` : t('gl.newAccount'), body: h('div', { class: 'stack' }, h('label', { class: 'f' }, t('gl.code'), code), h('label', { class: 'f' }, 'English', en), h('label', { class: 'f' }, 'العربية', ar),
      h('label', { class: 'f' }, t('gl.type'), type), a ? h('label', { class: 'f check' }, active, t('common.active')) : null),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const data = { code: code.value.trim(), name_en: en.value, name_ar: ar.value, type: type.value, active: active.checked };
        if (await act(() => a ? api.put('/accounting/chart/' + a.id, data) : api.post('/accounting/chart', data), t('common.saved'))) { close(); chart = []; draw(); } } })] });
  }

  draw();
}
