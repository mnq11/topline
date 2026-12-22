// Support tickets with SLA. Customers open and follow their own tickets; admins and accountants answer them.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDate, fmtDateTime, empty, clear, spinner } from '../ui.js';
import { formModal } from '../forms.js';

const CATS = ['order', 'delivery', 'product', 'invoice', 'other'], PRIOS = ['low', 'normal', 'high', 'urgent'], STATUSES = ['open', 'pending', 'resolved', 'closed'];
const P_TONE = { low: '', normal: '', high: 'warn', urgent: 'bad' }, S_TONE = { open: 'warn', pending: '', resolved: 'ok', closed: '' };
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));
const opts = (list, pre) => list.map(v => ({ value: v, label: t(pre + v) }));
const hoursLeft = iso => { const m = Math.round((new Date(iso).getTime() - Date.now()) / 6e4); const a = Math.abs(m); return (m < 0 ? '−' : '') + (a >= 60 ? Math.floor(a / 60) + 'h ' + (a % 60) + 'm' : a + 'm'); };

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.support'));
  const role = ctx.S.user.role, handler = ['admin', 'accountant'].includes(role);
  const st = { status: 'active', mine: false, q: '' };
  const top = h('div', {}), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    if (handler) {
      const s = await api.get('/support/summary');
      clear(top).append(h('div', { class: 'grid g3' }, tile(t('sup.open'), s.open, s.open ? 'warn' : ''), tile(t('sup.pending'), s.pending), tile(t('sup.breached'), s.breached, s.breached ? 'bad' : 'ok'),
        tile(t('sup.unassigned'), s.unassigned, s.unassigned ? 'warn' : ''), tile(t('sup.firstResponse'), s.avg_first_response_h == null ? '—' : s.avg_first_response_h + ' h'), tile(t('sup.slaMet'), s.sla_met_pct == null ? '—' : s.sla_met_pct + '%')));
    }
    const qs = new URLSearchParams(); if (st.status) qs.set('status', st.status); if (st.mine) qs.set('mine', '1'); if (st.q) qs.set('q', st.q);
    clear(body).append(spinner());
    const list = (await api.get('/support/tickets?' + qs)).items;
    const search = h('input', { type: 'search', placeholder: t('common.search'), value: st.q, onkeydown: e => { if (e.key === 'Enter') { st.q = e.target.value.trim(); draw(); } } });
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
        h('div', { class: 'chips' }, ['active', ...STATUSES, ''].map(s => h('button', { class: 'chip ' + (st.status === s ? 'on' : ''), onclick: () => { st.status = s; draw(); } }, s === '' ? t('wo.f_all') : s === 'active' ? t('sup.activeF') : t('sup.st_' + s))),
          handler ? h('button', { class: 'chip ' + (st.mine ? 'on' : ''), onclick: () => { st.mine = !st.mine; draw(); } }, t('sup.mine')) : null),
        h('div', { class: 'row' }, search, btn(t('sup.newTicket'), { kind: 'primary', icon: 'plus', onclick: newTicket }))),
      list.length ? h('div', { class: 'card flush' }, table([
        { label: t('ord.code'), render: x => h('b', {}, x.code) },
        { label: t('sup.subject'), render: x => h('div', {}, x.subject, handler ? h('div', { class: 'muted small' }, x.customer_business || x.customer_name || '') : null) },
        { label: t('sup.category'), render: x => t('sup.c_' + x.category) },
        { label: t('sup.priority'), render: x => pill(t('sup.p_' + x.priority), P_TONE[x.priority]) },
        { label: t('common.status'), render: x => pill(t('sup.st_' + x.status), S_TONE[x.status]) },
        ...(handler ? [{ label: t('sup.assignee'), render: x => x.assignee_name || '—' }] : []),
        { label: t('sup.sla'), render: x => ['open', 'pending'].includes(x.status) ? h('span', { class: x.breached ? 'bad' : 'muted' }, x.breached ? `${t('sup.breachedBy')} ${hoursLeft(x.sla_due_at).replace('−', '')}` : hoursLeft(x.sla_due_at)) : '—' }], list, { onRow: x => show(x.id) })) : empty('💬', t('sup.none'))));
  }

  async function newTicket() {
    const customers = handler ? (await api.get('/crm/customers').catch(() => ({ items: [] }))).items : [];
    formModal({ title: t('sup.newTicket'), wide: true, fields: [
      ...(handler && customers.length ? [{ key: 'customer_id', label: t('ord.customer'), type: 'select', placeholder: '—', options: customers.map(c => ({ value: c.id, label: c.business_name || c.name })), span: true }] : []),
      { key: 'subject', label: t('sup.subject'), required: true, span: true }, { key: 'category', label: t('sup.category'), type: 'select', options: opts(CATS, 'sup.c_'), value: 'other' },
      { key: 'priority', label: t('sup.priority'), type: 'select', options: opts(handler ? PRIOS : PRIOS.filter(p => p !== 'urgent'), 'sup.p_'), value: 'normal' },
      { key: 'body', label: t('sup.message'), type: 'textarea', required: true, span: true }],
    onSave: async d => { if (!d.category) d.category = 'other'; if (!d.priority) d.priority = 'normal'; const x = await api.post('/support/tickets', d); toast(t('sup.sent'), 'ok'); await draw(); show(x.id); } });
  }

  async function show(id) {
    closeModals();
    const x = await api.get('/support/tickets/' + id);
    const msg = h('textarea', { rows: 3, placeholder: t('sup.writeReply') }), internal = h('input', { type: 'checkbox' });
    const handlers = handler ? (await api.get('/support/handlers')).items : [];
    const upd = async patch => { try { await api.put('/support/tickets/' + id, patch); toast(t('common.saved'), 'ok'); await draw(); show(id); } catch (e) { toast(errMsg(e), 'bad'); } };
    const sel = (opts_, val, fn) => h('select', { onchange: e => fn(e.target.value) }, opts_.map(o => h('option', { value: o.value, selected: String(o.value) === String(val ?? '') }, o.label)));
    modal({ title: `${x.code} · ${x.subject}`, wide: true, body: h('div', { class: 'stack' },
      h('div', { class: 'chips' }, pill(t('sup.st_' + x.status), S_TONE[x.status]), pill(t('sup.p_' + x.priority), P_TONE[x.priority]), pill(t('sup.c_' + x.category)),
        x.invoice_code ? pill(x.invoice_code) : null, ['open', 'pending'].includes(x.status) ? pill(`${t('sup.sla')}: ${x.breached ? t('sup.breachedBy') + ' ' : ''}${hoursLeft(x.sla_due_at).replace('−', '')}`, x.breached ? 'bad' : '') : null),
      handler ? h('div', { class: 'grid g3' },
        h('label', { class: 'f' }, t('common.status'), sel(opts(STATUSES, 'sup.st_'), x.status, v => upd({ status: v }))),
        h('label', { class: 'f' }, t('sup.priority'), sel(opts(PRIOS, 'sup.p_'), x.priority, v => upd({ priority: v }))),
        h('label', { class: 'f' }, t('sup.assignee'), sel([{ value: '', label: '—' }, ...handlers.map(a => ({ value: a.id, label: a.name }))], x.assigned_to, v => upd({ assigned_to: v ? +v : null })))) : null,
      handler && x.customer_name ? h('div', { class: 'muted' }, `${t('ord.customer')}: ${x.customer_business || x.customer_name}`) : null,
      h('div', { class: 'stack' }, x.messages.map(m => h('div', { class: 'card', style: { padding: '10px 14px', background: m.internal ? 'var(--warn-bg, #fff7e6)' : (['admin', 'accountant'].includes(m.author_role) ? 'var(--surface-2, #f4f8f5)' : '') } },
        h('div', { class: 'row between' }, h('b', {}, m.author_name), h('span', { class: 'muted small' }, (m.internal ? t('sup.internal') + ' · ' : '') + fmtDateTime(m.created_at))), h('div', { style: { whiteSpace: 'pre-wrap' } }, m.body)))),
      x.status === 'closed' ? h('div', { class: 'notice' }, t('sup.closedNote')) : h('div', { class: 'stack' }, msg, handler ? h('label', { class: 'check' }, internal, t('sup.internalNote')) : null)),
    footer: close => [x.status === 'closed' ? null : btn(t('sup.send'), { kind: 'primary', onclick: async () => {
      if (msg.value.trim().length < 2) return toast(t('err.invalid_ticket'), 'bad');
      try { await api.post(`/support/tickets/${id}/reply`, { body: msg.value, internal: internal.checked }); toast(t('sup.sent'), 'ok'); await draw(); show(id); } catch (e) { toast(errMsg(e), 'bad'); }
    } }), btn(t('common.close'), { onclick: close })].filter(Boolean) });
  }

  await draw();
  if (/^\d+$/.test(params.parts[1] || '')) show(+params.parts[1]);
}
