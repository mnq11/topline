import { t } from '../i18n.js';
import { api } from '../api.js';
import { h, btn, ago, empty, money } from '../ui.js';

const ICON = { order_request: ['🛒', 'warn'], order_request_rejected: ['✖️', 'bad'], profit_paid: ['💷', ''], reservation_created: ['🧾', ''], backorder_queued: ['⏳', 'warn'], reservation_expiring: ['⏰', 'warn'], reservation_expired: ['⌛', 'bad'],
  reservation_cancelled: ['✖️', ''], backorder_fulfilled: ['📦', ''], invoice_issued: ['📄', ''], payment_recorded: ['💷', ''], invoice_overdue: ['❗', 'bad'],
  account_pending: ['👤', 'warn'], account_approved: ['✅', ''],
  po_ordered: ['🛒', ''], po_received: ['📥', ''], batch_expiring: ['🗓️', 'warn'], product_expiring: ['🗓️', 'warn'], many_expiring: ['🗓️', 'warn'], product_expired: ['⚠️', 'bad'], many_expired: ['⚠️', 'bad'], batch_expired: ['⚠️', 'bad'], credit_note_issued: ['↩️', ''], delivery_out: ['🚚', ''], delivery_done: ['📬', ''], delivery_failed: ['🚫', 'bad'], fleet_due: ['🗓️', 'warn'], vehicle_defect: ['🛠️', 'bad'], workorder_urgent: ['🔧', 'warn'], workorder_overdue: ['⏰', 'bad'], temp_alert: ['🌡️', 'bad'], product_recall: ['🚨', 'bad'], leave_requested: ['🌴', 'warn'], leave_approved: ['✅', ''], leave_rejected: ['🚫', 'bad'], ticket_new: ['💬', 'warn'], ticket_reply: ['💬', ''], ticket_customer_reply: ['💬', 'warn'], ticket_resolved: ['✅', ''], ticket_breach: ['⏰', 'bad'], till_variance: ['🧾', 'warn'], wa_order: ['💬', 'warn'], expense_pending: ['🧾', 'warn'], expense_approved: ['✅', ''], expense_rejected: ['🚫', 'bad'], product_edited: ['✏️', ''] };

export function describe(n) {
  const p = Object.assign({}, n.payload);
  if (p.total_p != null) p.total = money(p.total_p);
  if (p.amount_p != null) p.amount = money(p.amount_p);
  if (p.due_p != null) p.due = money(p.due_p);
  if (n.type === 'fleet_due') { p.what = t('fl.al_' + p.what); p.severity = t(p.severity === 'overdue' ? 'fl.overdueWord' : 'fl.soonWord'); }
  if (n.type === 'workorder_urgent') p.priority = t('mt.p_' + p.priority);
  const key = 'notif.' + n.type + (n.type === 'backorder_fulfilled' && !p.complete ? '_part' : '') + (n.type === 'payment_recorded' && p.paid ? '_full' : '') + (n.type === 'po_received' && !p.complete ? '_part' : '');
  return t(key, p);
}

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.notifications'));
  const box = h('div', { class: 'card flush' });
  async function load() {
    const r = await api.get('/notifications');
    box.replaceChildren(...(r.items.length ? r.items.map(n => {
      const [ic, tone] = ICON[n.type] || ['🔔', ''];
      return h('div', { class: 'notif ' + (n.read_at ? '' : 'unread'), onclick: async () => { if (!n.read_at) await api.patch(`/notifications/${n.id}/read`); ctx.refreshBadge(); if (n.link) location.hash = n.link; else load(); } },
        h('div', { class: 'ic ' + tone }, ic), h('div', { class: 'grow' }, h('div', { style: { fontWeight: n.read_at ? 500 : 700 } }, describe(n)), h('div', { class: 'muted small' }, ago(n.created_at))));
    }) : [empty('🔔', t('notif.none'))]));
    readAll.hidden = !r.unread;
  }
  const readAll = btn(t('notif.readAll'), { icon: 'check', onclick: async () => { await api.post('/notifications/read-all'); ctx.refreshBadge(); load(); } });
  view.append(h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('div', { class: 'muted' }, t('notif.help')), readAll), box));
  await load();
}
