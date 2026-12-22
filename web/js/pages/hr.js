// HR: employee records, leave, attendance (clock in/out) and payroll records. Staff see only their own area.
// This is a record keeper: PAYE, National Insurance and RTI come from the company's payroll provider.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, fmtDateTime, empty, clear, spinner, money, svg } from '../ui.js';
import { formModal } from '../forms.js';

const LEAVE_TONE = { pending: 'warn', approved: 'ok', rejected: 'bad', cancelled: '' };
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));
const opts = (list, pre) => list.map(v => ({ value: v, label: t(pre + v) }));
const iso = d => d.toISOString().slice(0, 10);
const hhmm = m => `${Math.floor((m || 0) / 60)}:${String((m || 0) % 60).padStart(2, '0')}`;

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.hr'));
  const role = ctx.S.user.role, manager = ['admin', 'accountant'].includes(role), admin = role === 'admin';
  const me0 = await api.get('/hr/me');
  const TABS = [...(me0.linked ? ['me'] : []), ...(manager ? ['employees', 'leave', 'attendance', 'payroll'] : [])];
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : TABS[0], leave: 'pending', emp: '', from: iso(new Date(Date.now() - 14 * 864e5)), to: iso(new Date()), year: String(new Date().getFullYear()) };
  const top = h('div', {}), tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, tabs, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());
  let emps = [];

  if (!TABS.length) { view.append(empty('👤', t('hr.notLinked'))); return; }

  async function draw() {
    clear(top);
    if (manager) {
      const s = await api.get('/hr/summary');
      top.append(h('div', { class: 'grid g3' }, tile(t('hr.active'), s.active), tile(t('hr.leavePending'), s.leave_pending, s.leave_pending ? 'warn' : ''),
        tile(t('hr.onLeaveToday'), s.on_leave_today), tile(t('hr.clockedIn'), s.clocked_in), tile(t('hr.payDraft'), s.payroll_draft, s.payroll_draft ? 'warn' : '')));
      emps = (await api.get('/hr/employees')).items;
    }
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('hr.tab_' + k))));
    clear(body).append(spinner());
    try { await ({ me, employees, leave, attendance, payroll })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }
  const act = async (fn, msg) => { try { await fn(); if (msg) toast(msg, 'ok'); return true; } catch (e) { toast(errMsg(e), 'bad'); return false; } };

  // ------------------------------------------------------------ my area (self service)
  async function me() {
    const m = await api.get('/hr/me');
    if (!m.linked) { clear(body).append(empty('👤', t('hr.notLinked'))); return; }
    const b = m.balance;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'card stack' }, h('div', { class: 'row between' }, h('div', {}, h('h3', { style: { margin: 0 } }, m.employee.name), h('div', { class: 'muted' }, m.employee.job_title || '')),
        m.clocked_in ? pill(`${t('hr.clockedIn')} · ${fmtDateTime(m.open_since)}`, 'ok') : pill(t('hr.clockedOut'))),
        h('div', { class: 'row' }, m.clocked_in ? btn(t('hr.clockOut'), { kind: 'danger', onclick: async () => { if (await act(() => api.post('/hr/me/clock', { action: 'out' }), t('hr.clockedOutOk'))) draw(); } })
          : btn(t('hr.clockIn'), { kind: 'primary', onclick: async () => { if (await act(() => api.post('/hr/me/clock', { action: 'in' }), t('hr.clockedInOk'))) draw(); } }))),
      h('div', { class: 'grid g3' }, tile(t('hr.entitlement'), b.entitlement), tile(t('hr.taken'), b.taken), tile(t('hr.remaining'), b.remaining, b.remaining < 3 ? 'warn' : 'ok')),
      h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, t('hr.myLeave')), btn(t('hr.requestLeave'), { kind: 'primary', icon: 'plus', onclick: () => leaveForm(null) })),
      m.leave.length ? h('div', { class: 'card flush' }, table(leaveCols(true), m.leave)) : empty('🌴', t('hr.noLeave')),
      h('h3', { style: { margin: 0 } }, t('hr.myHours')),
      m.attendance.length ? h('div', { class: 'card flush' }, table([
        { label: t('common.date'), render: a => fmtDate(a.work_date) }, { label: t('hr.in'), render: a => a.clock_in.slice(11, 16), cls: 'num' },
        { label: t('hr.out'), render: a => a.clock_out ? a.clock_out.slice(11, 16) : '…', cls: 'num' }, { label: t('hr.hours'), render: a => a.minutes != null ? hhmm(a.minutes) : '', align: 'end', cls: 'num' }], m.attendance)) : empty('⏱️', t('hr.noHours')),
      m.payslips.length ? h('div', { class: 'stack' }, h('h3', { style: { margin: 0 } }, t('hr.payslips')), h('div', { class: 'card flush' }, table([
        { label: t('hr.period'), render: p => `${fmtDate(p.period_start)} – ${fmtDate(p.period_end)}` },
        { label: t('hr.gross'), render: p => money(p.gross_p), align: 'end', cls: 'num' }, { label: t('hr.net'), render: p => money(p.net_p), align: 'end', cls: 'num' }], m.payslips))) : null));
  }

  function leaveCols(mine) {
    return [
      ...(mine ? [] : [{ label: t('hr.employee'), render: l => h('div', {}, l.employee_name, h('div', { class: 'muted small' }, l.employee_code)) }]),
      { label: t('common.type'), render: l => t('hr.k_' + l.kind) },
      { label: t('hr.period'), render: l => `${fmtDate(l.from_date)} – ${fmtDate(l.to_date)}` },
      { label: t('hr.days'), render: l => l.days, align: 'end', cls: 'num' },
      { label: t('common.status'), render: l => pill(t('hr.ls_' + l.status), LEAVE_TONE[l.status]) },
      { label: '', render: l => h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
        admin && l.status === 'pending' ? [btn(t('hr.approve'), { small: true, kind: 'primary', onclick: e => { e.stopPropagation(); decide(l, true); } }), btn(t('hr.reject'), { small: true, onclick: e => { e.stopPropagation(); decide(l, false); } })] : null,
        ['pending', 'approved'].includes(l.status) && l.to_date >= iso(new Date()) && (mine || admin) ? btn(t('mt.cancel'), { small: true, onclick: async e => { e.stopPropagation(); if (await confirmBox(t('hr.cancelLeaveAsk'), { danger: true })) { if (await act(() => api.post(`/hr/leave/${l.id}/cancel`), t('common.saved'))) draw(); } } }) : null) }];
  }
  async function decide(l, approve) {
    if (approve) { if (await act(() => api.post(`/hr/leave/${l.id}/decide`, { approve: true }), t('common.saved'))) draw(); return; }
    formModal({ title: `${t('hr.reject')} · ${l.employee_name}`, fields: [{ key: 'note', label: t('hr.reason'), span: true }],
      onSave: async d => { await api.post(`/hr/leave/${l.id}/decide`, { approve: false, note: d.note }); toast(t('common.saved'), 'ok'); draw(); } });
  }
  function leaveForm(empId) {
    formModal({ title: t('hr.requestLeave'), fields: [
      ...(empId === 'pick' ? [{ key: 'employee_id', label: t('hr.employee'), type: 'select', required: true, span: true, options: emps.filter(e => e.status === 'active').map(e => ({ value: e.id, label: e.name })) }] : []),
      { key: 'kind', label: t('common.type'), type: 'select', options: opts(['annual', 'sick', 'unpaid', 'other'], 'hr.k_'), value: 'annual' },
      { key: 'days', label: t('hr.days'), type: 'number', step: '0.5', min: '0.5', hint: t('hr.daysHint') },
      { key: 'from_date', label: t('hr.from'), type: 'date', required: true }, { key: 'to_date', label: t('hr.to'), type: 'date' },
      { key: 'note', label: t('ord.note'), span: true }],
    onSave: async d => { if (!d.kind) d.kind = 'annual'; if (empId === 'pick') await api.post('/hr/leave', d); else await api.post('/hr/me/leave', d); toast(t('hr.leaveSent'), 'ok'); draw(); } });
  }

  // ------------------------------------------------------------ employees
  async function employees() {
    clear(body).append(h('div', { class: 'stack' },
      admin ? h('div', { class: 'row' }, btn(t('hr.addEmployee'), { kind: 'primary', icon: 'plus', onclick: () => empForm() })) : null,
      emps.length ? h('div', { class: 'card flush' }, table([
        { label: t('hr.employee'), render: e => h('div', {}, h('b', {}, e.name), h('div', { class: 'muted small' }, `${e.code} · ${e.job_title || ''}`)) },
        { label: t('hr.department'), render: e => e.department || '—' },
        { label: t('hr.empType'), render: e => t('hr.t_' + e.employment_type) },
        { label: t('hr.pay'), render: e => e.pay_type === 'hourly' ? `${money(e.pay_rate_p)} / h` : `${money(e.pay_rate_p)} / ${t('hr.year')}`, align: 'end', cls: 'num' },
        { label: t('hr.remaining'), render: e => e.leave_left, align: 'end', cls: 'num' },
        { label: t('common.status'), render: e => e.status === 'active' ? pill(t('common.active'), 'ok') : pill(t('hr.left'), 'warn') }], emps, { onRow: e => admin && empForm(e) })) : empty('👥', t('hr.noEmployees'))));
  }
  async function empForm(e) {
    const accts = (await api.get('/accounts')).filter(a => ['admin', 'warehouse', 'accountant', 'driver'].includes(a.role));
    formModal({ title: e ? `${e.code} · ${e.name}` : t('hr.addEmployee'), wide: true, intro: t('hr.privacyNote'), fields: [
      { key: 'name', label: t('hr.name'), value: e && e.name, required: true }, { key: 'job_title', label: t('hr.jobTitle'), value: e && e.job_title },
      { key: 'department', label: t('hr.department'), value: e && e.department }, { key: 'employment_type', label: t('hr.empType'), type: 'select', options: opts(['full_time', 'part_time', 'casual', 'contractor'], 'hr.t_'), value: e ? e.employment_type : 'full_time' },
      { key: 'email', label: 'Email', value: e && e.email }, { key: 'phone', label: t('acc.phone'), value: e && e.phone },
      { key: 'pay_type', label: t('hr.payType'), type: 'select', options: opts(['salary', 'hourly'], 'hr.p_'), value: e ? e.pay_type : 'salary' },
      { key: 'pay_rate_p', label: t('hr.payRate'), type: 'money', value: e ? e.pay_rate_p : 0, hint: t('hr.payRateHint') },
      { key: 'hours_per_week', label: t('hr.hoursWeek'), type: 'number', step: '0.5', value: e ? e.hours_per_week : 40 }, { key: 'leave_days', label: t('hr.entitlement'), type: 'number', step: '0.5', value: e ? e.leave_days : 28 },
      { key: 'start_date', label: t('hr.start'), type: 'date', value: e && e.start_date }, { key: 'end_date', label: t('hr.end'), type: 'date', value: e && e.end_date },
      { key: 'account_id', label: t('hr.login'), type: 'select', placeholder: t('hr.noLogin'), span: true, options: accts.map(a => ({ value: a.id, label: `${a.name} · ${a.email}` })), value: e && e.account_id, hint: t('hr.loginHint') },
      { key: 'notes', label: t('ord.note'), value: e && e.notes, span: true }],
    onSave: async d => { d.pay_rate_p = d.pay_rate_p || 0; if (e) await api.put('/hr/employees/' + e.id, d); else await api.post('/hr/employees', d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  // ------------------------------------------------------------ leave (management)
  async function leave() {
    const list = (await api.get('/hr/leave' + (st.leave ? '?status=' + st.leave : ''))).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
        h('div', { class: 'chips' }, ['pending', 'approved', 'rejected', ''].map(s => h('button', { class: 'chip ' + (st.leave === s ? 'on' : ''), onclick: () => { st.leave = s; draw(); } }, s ? t('hr.ls_' + s) : t('wo.f_all')))),
        admin ? btn(t('hr.addLeave'), { kind: 'primary', icon: 'plus', onclick: () => leaveForm('pick') }) : null),
      list.length ? h('div', { class: 'card flush' }, table(leaveCols(false), list)) : empty('🌴', t('hr.noLeave'))));
  }

  // ------------------------------------------------------------ attendance
  async function attendance() {
    const r = await api.get(`/hr/attendance?from=${st.from}&to=${st.to}` + (st.emp ? '&employee_id=' + st.emp : ''));
    const dateIn = (k) => h('input', { type: 'date', dir: 'ltr', value: st[k], onchange: ev => { st[k] = ev.target.value; draw(); } });
    const sel = h('select', { onchange: ev => { st.emp = ev.target.value; draw(); } }, h('option', { value: '' }, t('wo.f_all')), emps.map(e => h('option', { value: e.id, selected: String(e.id) === st.emp }, e.name)));
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row', style: { flexWrap: 'wrap', alignItems: 'end' } }, h('label', { class: 'f' }, t('hr.from'), dateIn('from')), h('label', { class: 'f' }, t('hr.to'), dateIn('to')), h('label', { class: 'f' }, t('hr.employee'), sel),
        admin ? btn(t('hr.addHours'), { kind: 'primary', icon: 'plus', onclick: hoursForm }) : null),
      Object.keys(r.hours).length ? h('div', { class: 'chips' }, Object.entries(r.hours).map(([n, v]) => pill(`${n}: ${v} h`))) : null,
      r.items.length ? h('div', { class: 'card flush' }, table([
        { label: t('common.date'), render: a => fmtDate(a.work_date) }, { label: t('hr.employee'), render: a => a.employee_name },
        { label: t('hr.in'), render: a => a.clock_in.slice(11, 16), cls: 'num' }, { label: t('hr.out'), render: a => a.clock_out ? a.clock_out.slice(11, 16) : '…', cls: 'num' },
        { label: t('hr.hours'), render: a => a.minutes != null ? hhmm(a.minutes) : '', align: 'end', cls: 'num' },
        { label: t('hr.source'), render: a => t('hr.src_' + a.source) }], r.items)) : empty('⏱️', t('hr.noHours'))));
  }
  function hoursForm() {
    formModal({ title: t('hr.addHours'), fields: [
      { key: 'employee_id', label: t('hr.employee'), type: 'select', required: true, span: true, options: emps.filter(e => e.status === 'active').map(e => ({ value: e.id, label: e.name })) },
      { key: 'work_date', label: t('common.date'), type: 'date', required: true, value: iso(new Date()), span: true },
      { key: 'from_time', label: t('hr.in'), type: 'time', required: true, value: '09:00' }, { key: 'to_time', label: t('hr.out'), type: 'time', required: true, value: '17:00' },
      { key: 'note', label: t('ord.note'), span: true }],
    onSave: async d => { await api.post('/hr/attendance', d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  // ------------------------------------------------------------ payroll records
  async function payroll() {
    const r = await api.get(`/hr/payroll?year=${st.year}`);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'notice' }, t('hr.payNote')),
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } }, btn(t('hr.addPay'), { kind: 'primary', icon: 'plus', onclick: () => payForm() }),
        h('a', { class: 'btn', href: '/api/v1/hr/payroll?format=csv', download: '' }, svg('download'), t('common.export'))),
      r.cost.length ? h('div', { class: 'card flush' }, table([
        { label: t('hr.month'), render: c => c.month }, { label: t('hr.records'), render: c => c.records, align: 'end', cls: 'num' },
        { label: t('hr.gross'), render: c => money(c.gross_p), align: 'end', cls: 'num' }, { label: t('hr.deductions'), render: c => money(c.deductions_p), align: 'end', cls: 'num' },
        { label: t('hr.net'), render: c => money(c.net_p), align: 'end', cls: 'num' }], r.cost)) : null,
      r.items.length ? h('div', { class: 'card flush' }, table([
        { label: t('hr.employee'), render: p => h('div', {}, p.employee_name, h('div', { class: 'muted small' }, p.employee_code)) },
        { label: t('hr.period'), render: p => `${fmtDate(p.period_start)} – ${fmtDate(p.period_end)}` },
        { label: t('hr.gross'), render: p => money(p.gross_p), align: 'end', cls: 'num' }, { label: t('hr.tax'), render: p => money(p.tax_p), align: 'end', cls: 'num' },
        { label: 'NI', render: p => money(p.ni_p), align: 'end', cls: 'num' }, { label: t('hr.net'), render: p => money(p.net_p), align: 'end', cls: 'num' },
        { label: t('common.status'), render: p => pill(t('hr.ps_' + p.status), p.status === 'paid' ? 'ok' : 'warn') },
        { label: '', render: p => p.status === 'draft' ? h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
          btn(t('hr.markPaid'), { small: true, kind: 'primary', onclick: async () => { if (await act(() => api.post(`/hr/payroll/${p.id}/pay`), t('common.saved'))) draw(); } }),
          btn(t('common.cancel'), { small: true, onclick: async () => { if (await confirmBox(t('hr.delPayAsk'), { danger: true })) { if (await act(() => api.post(`/hr/payroll/${p.id}/delete`), t('common.saved'))) draw(); } } })) : '' }], r.items)) : empty('💷', t('hr.noPay'))));
  }
  function payForm() {
    const month0 = new Date(), a = new Date(month0.getFullYear(), month0.getMonth() - 1, 1), b = new Date(month0.getFullYear(), month0.getMonth(), 0);
    formModal({ title: t('hr.addPay'), wide: true, intro: t('hr.payNote'), fields: [
      { key: 'employee_id', label: t('hr.employee'), type: 'select', required: true, span: true, options: emps.filter(e => e.status === 'active').map(e => ({ value: e.id, label: e.name })) },
      { key: 'period_start', label: t('hr.from'), type: 'date', required: true, value: iso(new Date(a.getTime() - a.getTimezoneOffset() * 6e4)) }, { key: 'period_end', label: t('hr.to'), type: 'date', required: true, value: iso(new Date(b.getTime() - b.getTimezoneOffset() * 6e4)) },
      { key: 'gross_p', label: t('hr.gross'), type: 'money', hint: t('hr.grossHint'), required: true }, { key: 'tax_p', label: t('hr.tax'), type: 'money' },
      { key: 'ni_p', label: 'NI', type: 'money' }, { key: 'other_p', label: t('hr.otherDed'), type: 'money' }, { key: 'note', label: t('ord.note'), span: true }],
    extra: btn(t('hr.suggest'), { small: true, onclick: async ev => {
      const m = ev.target.closest('.modal-bg'), q = m.querySelectorAll('select, input'), vals = [...q];
      const emp = vals[0].value, from = vals[1].value, to = vals[2].value;
      if (!emp || !from || !to) return toast(t('hr.pickFirst'), 'warn');
      try { const s = await api.get(`/hr/payroll/suggest?employee_id=${emp}&from=${from}&to=${to}`); vals[3].value = (s.gross_p / 100).toFixed(2); toast(s.basis === 'hourly' ? t('hr.suggestedHours', { h: s.hours }) : t('hr.suggestedSalary', { d: s.days }), 'ok'); } catch (e) { toast(errMsg(e), 'bad'); }
    } }),
    onSave: async d => { ['gross_p', 'tax_p', 'ni_p', 'other_p'].forEach(k => { d[k] = d[k] || 0; }); await api.post('/hr/payroll', d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  draw();
}
