import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, badge, pill, table, ago, fmtDate, customerLabel, confirmBox, toast, empty, clear, spinner, prodCell } from '../ui.js';

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.backorders'));
  const staff = ctx.S.user.role !== 'customer';
  const st = { status: 'open' };
  const box = h('div', {}), chips = h('div', { class: 'chips' });
  const opts = [['open', t('bo.open')], ['allocated', t('backorder.allocated')], ['cancelled', t('backorder.cancelled')], ['', t('common.all')]];

  async function load() {
    clear(chips).append(...opts.map(([v, l]) => h('button', { class: 'chip ' + (st.status === v ? 'on' : ''), onclick: () => { st.status = v; load(); } }, l)));
    clear(box).append(spinner());
    let rows = await api.get('/backorders');
    if (st.status === 'open') rows = rows.filter(r => r.status === 'queued' || r.status === 'partially_allocated');
    else if (st.status) rows = rows.filter(r => r.status === st.status);
    clear(box);
    if (!rows.length) return box.append(h('div', { class: 'card' }, empty('⏳', t('bo.none'))));
    box.append(h('div', { class: 'card flush' }, table([
      { label: t('ord.code'), render: r => r.code },
      { label: t('inv.product'), render: r => prodCell(r.sku, r.name, r.sku) },
      { label: t('ord.customer'), render: r => customerLabel(r) },
      { label: t('bo.origin'), render: r => r.origin_reservation_id ? h('a', { href: '#/orders/' + r.origin_reservation_id }, r.origin_code) : '—' },
      { label: t('bo.needed'), render: r => r.qty_needed, align: 'end' },
      { label: t('bo.allocated'), render: r => r.qty_allocated, align: 'end' },
      { label: t('bo.waiting'), render: r => r.waiting ? pill(r.waiting, 'warn') : '—', align: 'end' },
      { label: t('bo.queued'), render: r => h('span', { title: fmtDate(r.created_at) }, ago(r.created_at)) },
      { label: t('common.status'), render: r => badge('backorder', r.status) },
      staff ? { label: '', render: r => (r.status === 'queued' || r.status === 'partially_allocated') ? btn(t('common.cancel'), { small: true, kind: 'danger', onclick: async () => {
        if (!await confirmBox(t('bo.cancelConfirm'), { danger: true })) return;
        try { await api.post(`/backorders/${r.id}/cancel`); toast(t('common.saved'), 'ok'); load(); } catch (e) { toast(errMsg(e), 'bad'); }
      } }) : '' } : null,
    ].filter(Boolean), rows)));
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('bo.help')), chips, box));
  await load();
}
