// CRM: lead pipeline, follow-up tasks, and a customer overview that shows who has stopped ordering.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDate, fmtDateTime, empty, clear, spinner, money } from '../ui.js';
import { formModal } from '../forms.js';

const TABS = ['pipeline', 'tasks', 'customers'];
const STAGES = ['new', 'contacted', 'qualified', 'won', 'lost'], SOURCES = ['walk_in', 'referral', 'phone', 'whatsapp', 'website', 'visit', 'other'], KINDS = ['call', 'visit', 'email', 'whatsapp', 'note', 'task'];
const TONE = { new: '', contacted: '', qualified: 'ok', won: 'ok', lost: 'bad' };
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));
const opts = (list, pre) => list.map(v => ({ value: v, label: t(pre + v) }));

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.crm'));
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'pipeline', stage: '', quiet: false, q: '' };
  const top = h('div', {}), tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, tabs, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    const s = await api.get('/crm/summary');
    const p = s.pipeline, n = k => (p[k] ? p[k].n : 0);
    clear(top).append(h('div', { class: 'grid g3' }, tile(t('crm.openLeads'), n('new') + n('contacted') + n('qualified')), tile(t('crm.overdueFollow'), s.overdue_follow_ups, s.overdue_follow_ups ? 'warn' : ''),
      tile(t('crm.quietCustomers'), s.quiet_customers, s.quiet_customers ? 'warn' : ''), tile(t('crm.pipelineValue'), money(['new', 'contacted', 'qualified'].reduce((a, k) => a + (p[k] ? p[k].value_p : 0), 0)) + ' / ' + t('crm.month')),
      tile(t('crm.tasksOpen'), s.tasks_open), tile(t('crm.winRate'), s.win_rate_pct == null ? '—' : s.win_rate_pct + '%')));
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('crm.tab_' + k))));
    clear(body).append(spinner());
    try { await ({ pipeline, tasks, customers })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  // ------------------------------------------------------------ pipeline
  async function pipeline() {
    const list = (await api.get('/crm/leads' + (st.stage ? '?status=' + st.stage : ''))).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
        h('div', { class: 'chips' }, ['', ...STAGES].map(s => h('button', { class: 'chip ' + (st.stage === s ? 'on' : ''), onclick: () => { st.stage = s; draw(); } }, s ? t('crm.st_' + s) : t('wo.f_all')))),
        btn(t('crm.addLead'), { kind: 'primary', icon: 'plus', onclick: () => leadForm() })),
      list.length ? h('div', { class: 'card flush' }, table([
        { label: t('crm.lead'), render: l => h('div', {}, h('b', {}, l.name), h('div', { class: 'muted small' }, [l.business_name, l.code].filter(Boolean).join(' · '))) },
        { label: t('crm.source'), render: l => t('crm.src_' + l.source) },
        { label: t('common.status'), render: l => pill(t('crm.st_' + l.status), TONE[l.status]) },
        { label: t('crm.estMonthly'), render: l => l.est_monthly_p ? money(l.est_monthly_p) : '—', align: 'end', cls: 'num' },
        { label: t('crm.nextAction'), render: l => l.next_action_date ? h('span', { class: l.overdue ? 'bad' : '' }, fmtDate(l.next_action_date)) : '—' }], list, { onRow: l => showLead(l.id) })) : empty('🎯', t('crm.noLeads'))));
  }

  async function leadForm(l) {
    const cs = (await api.get('/crm/customers')).items;
    formModal({ title: l ? l.name : t('crm.addLead'), wide: true, fields: [
      { key: 'name', label: t('hr.name'), value: l && l.name, required: true }, { key: 'business_name', label: t('crm.business'), value: l && l.business_name },
      { key: 'phone', label: t('acc.phone'), value: l && l.phone }, { key: 'email', label: 'Email', value: l && l.email },
      { key: 'city', label: t('crm.city'), value: l && l.city, }, { key: 'source', label: t('crm.source'), type: 'select', options: opts(SOURCES, 'crm.src_'), value: l ? l.source : 'walk_in' },
      { key: 'status', label: t('common.status'), type: 'select', options: opts(STAGES, 'crm.st_'), value: l ? l.status : 'new' }, { key: 'est_monthly_p', label: t('crm.estMonthly'), type: 'money', value: l ? l.est_monthly_p : 0 },
      { key: 'next_action_date', label: t('crm.nextAction'), type: 'date', value: l && l.next_action_date },
      { key: 'customer_id', label: t('crm.linkedCustomer'), type: 'select', placeholder: '—', options: cs.map(c => ({ value: c.id, label: c.business_name || c.name })), value: l && l.customer_id, hint: t('crm.linkHint') },
      { key: 'lost_reason', label: t('crm.lostReason'), value: l && l.lost_reason, span: true }, { key: 'notes', label: t('ord.note'), value: l && l.notes, span: true }],
    onSave: async d => { d.est_monthly_p = d.est_monthly_p || 0; if (l) await api.put('/crm/leads/' + l.id, d); else await api.post('/crm/leads', d); toast(t('common.saved'), 'ok'); closeModals(); draw(); } });
  }

  async function showLead(id) {
    const l = await api.get('/crm/leads/' + id);
    modal({ title: `${l.code} · ${l.name}`, wide: true, body: h('div', { class: 'stack' },
      h('div', { class: 'chips' }, pill(t('crm.st_' + l.status), TONE[l.status]), pill(t('crm.src_' + l.source)), l.est_monthly_p ? pill(money(l.est_monthly_p) + ' / ' + t('crm.month')) : null, l.customer_name ? pill('→ ' + l.customer_name, 'ok') : null),
      h('div', { class: 'grid g2' }, ...[[t('crm.business'), l.business_name], [t('acc.phone'), l.phone], ['Email', l.email], [t('crm.nextAction'), l.next_action_date && fmtDate(l.next_action_date)], [t('crm.owner'), l.owner_name]].map(([k, v]) => h('div', {}, h('div', { class: 'muted small' }, k), h('div', {}, v || '—')))),
      l.notes ? h('div', { class: 'muted' }, l.notes) : null, l.lost_reason ? h('div', { class: 'notice bad' }, l.lost_reason) : null,
      h('h3', { style: { margin: 0 } }, t('crm.activity')),
      l.activities.length ? h('div', { class: 'stack' }, l.activities.map(a => h('div', { class: 'card', style: { padding: '8px 12px' } }, h('div', { class: 'row between' }, pill(t('crm.k_' + a.kind), a.kind === 'task' && !a.done ? 'warn' : ''), h('span', { class: 'muted small' }, `${a.by_name || ''} · ${fmtDateTime(a.created_at)}`)), h('div', {}, a.summary), a.due_date ? h('div', { class: 'muted small' }, `${t('crm.due')}: ${fmtDate(a.due_date)}${a.kind === 'task' && a.done ? ' ✓' : ''}`) : null))) : h('div', { class: 'muted' }, t('crm.noActivity'))),
    footer: close => [btn(t('crm.logActivity'), { kind: 'primary', onclick: () => { close(); activityForm({ lead_id: l.id }, () => showLead(id)); } }), btn(t('common.edit'), { onclick: () => { close(); leadForm(l); } }), btn(t('common.close'), { onclick: close })] });
  }

  function activityForm(target, after) {
    formModal({ title: t('crm.logActivity'), fields: [
      { key: 'kind', label: t('common.type'), type: 'select', options: opts(KINDS, 'crm.k_'), value: 'call' }, { key: 'due_date', label: t('crm.due'), type: 'date', hint: t('crm.dueHint') },
      { key: 'summary', label: t('crm.summary'), type: 'textarea', required: true, span: true }],
    onSave: async d => { if (!d.kind) d.kind = 'call'; await api.post('/crm/activities', Object.assign({}, target, d)); toast(t('common.saved'), 'ok'); draw(); if (after) after(); } });
  }

  // ------------------------------------------------------------ tasks
  async function tasks() {
    const list = (await api.get('/crm/tasks')).items;
    clear(body).append(list.length ? h('div', { class: 'card flush' }, table([
      { label: t('crm.task'), render: a => h('div', {}, a.summary, h('div', { class: 'muted small' }, a.lead_name || a.customer_name || '')) },
      { label: t('crm.due'), render: a => a.due_date ? h('span', { class: a.overdue ? 'bad' : '' }, fmtDate(a.due_date)) : '—' },
      { label: t('ord.by'), render: a => a.by_name || '' },
      { label: '', render: a => btn(t('crm.markDone'), { small: true, kind: 'primary', onclick: async () => { try { await api.post(`/crm/activities/${a.id}/done`); draw(); } catch (e) { toast(errMsg(e), 'bad'); } } }) }], list)) : empty('✅', t('crm.noTasks')));
  }

  // ------------------------------------------------------------ customers
  async function customers() {
    const list = (await api.get('/crm/customers' + (st.quiet ? '?quiet=1' : ''))).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'chips' }, h('button', { class: 'chip ' + (!st.quiet ? 'on' : ''), onclick: () => { st.quiet = false; draw(); } }, t('wo.f_all')), h('button', { class: 'chip ' + (st.quiet ? 'on' : ''), onclick: () => { st.quiet = true; draw(); } }, t('crm.quietOnly'))),
      list.length ? h('div', { class: 'card flush' }, table([
        { label: t('ord.customer'), render: c => h('div', {}, h('b', {}, c.business_name || c.name), h('div', { class: 'muted small' }, `${c.code} · ${c.city || ''}`)) },
        { label: t('crm.lastOrder'), render: c => c.last_order ? h('span', { class: c.quiet ? 'bad' : '' }, `${fmtDate(c.last_order)} (${t('crm.daysAgo', { n: c.days_since })})`) : h('span', { class: 'bad' }, t('crm.never')) },
        { label: t('crm.orders90'), render: c => c.orders_90d, align: 'end', cls: 'num' }, { label: t('crm.revenue90'), render: c => money(c.revenue_90d_p), align: 'end', cls: 'num' },
        { label: t('crm.outstanding'), render: c => c.outstanding_p ? money(c.outstanding_p) : '—', align: 'end', cls: 'num' },
        { label: t('crm.lastContact'), render: c => c.last_contact ? fmtDate(c.last_contact) : '—' }], list, { onRow: showCustomer })) : empty('👥', t('common.noResults'))));
  }
  async function showCustomer(c) {
    const acts = (await api.get(`/crm/customers/${c.id}/activities`)).items;
    modal({ title: c.business_name || c.name, wide: true, body: h('div', { class: 'stack' }, c.phone ? h('div', {}, h('span', { class: 'muted' }, t('acc.phone') + ': '), h('span', { dir: 'ltr' }, c.phone)) : null,
      acts.length ? h('div', { class: 'stack' }, acts.map(a => h('div', { class: 'card', style: { padding: '8px 12px' } }, h('div', { class: 'row between' }, pill(t('crm.k_' + a.kind), a.kind === 'task' && !a.done ? 'warn' : ''), h('span', { class: 'muted small' }, `${a.by_name || ''} · ${fmtDateTime(a.created_at)}`)), h('div', {}, a.summary)))) : h('div', { class: 'muted' }, t('crm.noActivity'))),
    footer: close => [btn(t('crm.logActivity'), { kind: 'primary', onclick: () => { close(); activityForm({ customer_id: c.id }, () => showCustomer(c)); } }), btn(t('common.close'), { onclick: close })] });
  }

  draw();
}
