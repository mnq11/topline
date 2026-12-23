import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, money, badge, pill, toast, table, countdown, fmtDate, fmtDateTime, customerLabel, confirmBox, debounce, empty, clear, spinner, prodCell, pstack, modal } from '../ui.js';
import { emptyCart, saveCart } from '../cart.js';
import { discLabel, discountInput, chargesEditor } from '../linecalc.js';

export default async function (view, params, ctx) {
  if (params.id) return detail(view, params.id, ctx);
  ctx.setTitle(t('nav.orders'));
  const { S } = ctx, staff = S.user.role !== 'customer';
  const st = { status: params.query.get('status') || '', q: '' };
  const list = h('div', {}), chips = h('div', { class: 'chips' });
  const statuses = ['', 'active', 'backordered', 'converted', 'expired', 'cancelled'];

  const reqBox = h('div', {});
  async function requests() {              // baskets sent by customers, not reserved yet
    if (!['admin', 'distributor', 'customer'].includes(S.user.role)) return;
    const items = (await api.get('/order-requests?status=new')).items;
    clear(reqBox).append(items.length ? h('div', { class: 'card stack' }, h('h2', {}, t(staff ? 'req.title' : 'req.mine')), items.map(r => h('div', { class: 'row between reqrow' },
      h('div', {}, h('b', {}, r.code), ' · ', staff ? customerLabel(r) : fmtDateTime(r.created_at), h('div', { class: 'muted small', dir: 'auto' }, r.items.map(i => `${i.qty} × ${i.name}`).join('، ')), r.note ? h('div', { class: 'small', dir: 'auto' }, '“' + r.note + '”') : null),
      h('div', { class: 'row' }, staff ? btn(t('req.make'), { small: true, kind: 'primary', onclick: () => take(r) }) : null,
        btn(t(staff ? 'req.reject' : 'req.cancel'), { small: true, onclick: async () => { if (!await confirmBox(t(staff ? 'req.rejectAsk' : 'req.cancelAsk'), { danger: true })) return; try { await api.post(`/order-requests/${r.id}/close`); } catch (e) { toast(errMsg(e), 'bad'); } requests(); } }))))) : '');
  }
  async function take(r) {
    if (Object.keys(S.cart.items).length && !await confirmBox(t('req.replaceAsk'))) return;
    emptyCart();
    Object.assign(S.cart, { customerId: String(r.customer_id), requestId: r.id, items: Object.fromEntries(r.items.map(i => [i.product_id, i.qty])) });
    saveCart(); ctx.nav('new-order?cart=1');
  }

  async function load() {
    clear(chips).append(...statuses.map(s => h('button', { class: 'chip ' + (st.status === s ? 'on' : ''), onclick: () => { st.status = s; load(); } }, s ? t('order.' + s) : t('common.all'))));
    clear(list).append(spinner());
    const rows = await api.get('/reservations?' + new URLSearchParams({ status: st.status, q: st.q }));
    clear(list);
    if (!rows.length) return list.append(h('div', { class: 'card' }, empty('🧾', t('ord.none'))));
    list.append(h('div', { class: 'card flush' }, table([
      { label: t('ord.code'), render: r => h('b', {}, r.code, r.source === 'backorder' ? h('span', { class: 'muted small' }, ' ↩') : '') },
      { label: t('ord.items'), render: r => pstack(r.thumb_skus, r.line_count) },
      { label: t('ord.customer'), render: r => customerLabel(r) },
      staff ? { label: t('ord.by'), render: r => r.creator_name } : null,
      { label: t('ord.created'), render: r => fmtDate(r.created_at) },
      { label: t('ord.expires'), render: r => { if (r.status !== 'active') return '—'; const c = countdown(r.expires_at); return h('span', { class: 'countdown ' + (c.soon ? 'soon' : '') }, c.text); } },
      { label: t('ord.held'), render: r => `${r.units_held}/${r.units_requested}`, align: 'end' },
      { label: t('ord.waiting'), render: r => r.units_waiting ? pill(r.units_waiting, 'warn') : '—', align: 'end' },
      { label: t('ord.net'), render: r => money(r.net_p), align: 'end' },
      { label: t('common.status'), render: r => badge('order', r.status) },
    ].filter(Boolean), rows, { onRow: r => ctx.nav('orders/' + r.id) })));
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'row' },
    h('div', { class: 'grow', style: { minWidth: '200px' } }, h('input', { type: 'search', placeholder: t('ord.searchPh'), oninput: debounce(e => { st.q = e.target.value; load(); }, 250) })),
    staff ? btn(t('nav.neworder'), { kind: 'primary', icon: 'plus', onclick: () => ctx.nav('new-order') }) : null), reqBox, chips, list));
  requests();
  await load();
}

async function detail(view, id, ctx) {
  const { S } = ctx, staff = S.user.role !== 'customer';
  const o = await api.get('/reservations/' + id);
  ctx.setTitle(o.code);
  const c = o.status === 'active' ? countdown(o.expires_at) : null;
  const vatOn = S.settings.vat_registered === '1';
  const canAct = staff && (S.user.role === 'admin' || o.creator_account_id === S.user.id);
  const act = (fn, msg) => async () => { try { await fn(); if (msg) toast(msg, 'ok'); ctx.refreshBadge(); ctx.reload(); } catch (e) { toast(errMsg(e), 'bad'); } };

  const actions = h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav('orders') }));
  if (canAct && o.status === 'active') actions.append(btn(t('ord.convert'), { kind: 'primary', icon: 'invoices', onclick: async () => {
    if (!await confirmBox(t('ord.convertConfirm', { total: money(o.total_p) }))) return;
    try { const r = await api.post(`/reservations/${o.id}/convert-to-invoice`); toast(t('ord.invoiced', { code: r.code }), 'ok'); ctx.nav('invoices/' + r.invoice_id); } catch (e) { toast(errMsg(e), 'bad'); }
  } }));
  if (canAct && (o.status === 'active' || o.status === 'backordered')) actions.append(btn(t('ord.cancel'), { kind: 'danger', icon: 'x', onclick: async () => {
    if (await confirmBox(t('ord.cancelConfirm'), { danger: true })) act(() => api.post(`/reservations/${o.id}/cancel`), t('ord.cancelled'))();
  } }));
  if (canAct && (o.status === 'active' || o.status === 'backordered')) actions.append(btn(t('disc.edit'), { icon: 'pricing', onclick: editPricing }));
  function editPricing() {
    const rows = o.items.map(i => ({ i, d: discountInput(i.disc_kind ? { kind: i.disc_kind, value: i.disc_value } : null, i.name) }));
    const rates = [...new Set(o.items.map(i => i.vat_rate))];
    const ch = chargesEditor(o.charges, { vatOn, defaultRate: rates.length === 1 && [0, 5, 20].includes(rates[0]) ? rates[0] : 20 });
    const send = async (close, override) => {
      const items = rows.map(r => ({ id: r.i.id, d: r.d.get() })), charges = ch.get();
      if (!charges || items.some(x => Number.isNaN(x.d))) return toast(t('err.invalid_amount'), 'bad');
      try {
        await api.put(`/reservations/${o.id}/pricing`, { items: items.map(x => ({ id: x.id, disc_kind: x.d?.kind, disc_value: x.d?.value })), charges, override_credit: override });
        toast(t('common.saved'), 'ok'); close(); ctx.reload();
      } catch (e) {
        if (['credit_limit_exceeded', 'credit_hold'].includes(e.code) && S.user.role === 'admin' && !override && await confirmBox(errMsg(e) + ' — ' + t('cr.overrideAsk'), { danger: true, okLabel: t('cr.override') })) return send(close, true);
        toast(errMsg(e), 'bad');
      }
    };
    modal({ title: t('disc.edit') + ' — ' + o.code, wide: true, body: h('div', { class: 'stack' }, h('div', { class: 'muted small' }, t('disc.help')),
      rows.map(r => h('div', { class: 'row between' }, h('div', { class: 'grow' }, prodCell(r.i.sku, r.i.name, `${r.i.qty_requested} × ${money(r.i.unit_price_p)}`)), r.d.el)), h('h3', {}, t('chg.title')), ch.el),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: () => send(close, false) })] });
  }
  if (o.invoice_id) actions.append(btn(t('ord.viewInvoice', { code: o.invoice_code }), { icon: 'invoices', onclick: () => ctx.nav('invoices/' + o.invoice_id) }));
  if (S.dev && S.user.role === 'admin' && o.status === 'active') actions.append(btn(t('dev.age'), { small: true, onclick: act(async () => { await api.post('/dev/age-reservation', { id: o.id, hours: 6 * 24 }); }, t('dev.aged')) }),
    btn(t('dev.runCron'), { small: true, onclick: act(() => api.post('/dev/run-cron'), t('dev.cronDone')) }));

  const lines = table([
    { label: t('inv.product'), render: i => prodCell(i.sku, i.name, i.sku + ' · ' + (i.pack_desc || '')) },
    { label: t('ord.requested'), render: i => i.qty_requested, align: 'end' },
    { label: t('ord.reserved'), render: i => i.qty_reserved ? pill(i.qty_reserved, 'ok') : '—', align: 'end' },
    { label: t('ord.waiting'), render: i => o.source === 'backorder' ? '—' : (i.qty_requested - i.qty_reserved ? pill(i.qty_requested - i.qty_reserved, 'warn') : '—'), align: 'end' },
    { label: t('ord.unitPrice'), render: i => money(i.unit_price_p), align: 'end' },
    o.items.some(i => i.disc_kind) ? { label: t('disc.label'), render: i => i.disc_p ? discLabel(i) : i.disc_kind === 'pct' ? i.disc_value / 100 + '%' : i.disc_kind ? money(i.disc_value) : '—', align: 'end' } : null,
    { label: t('ord.lineTotal'), render: i => money(i.line_net_p), align: 'end' },
  ].filter(Boolean), o.items);

  const bo = o.backorders.length ? h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 0' } }, h('h2', {}, t('nav.backorders'))), table([
    { label: t('ord.code'), render: b => b.code }, { label: t('inv.product'), render: b => h('span', { dir: 'ltr' }, b.name) },
    { label: t('bo.needed'), render: b => b.qty_needed, align: 'end' }, { label: t('bo.allocated'), render: b => b.qty_allocated, align: 'end' },
    { label: t('common.status'), render: b => badge('backorder', b.status) },
  ], o.backorders)) : null;

  view.append(h('div', { class: 'stack' }, actions,
    o.status === 'backordered' ? h('div', { class: 'notice warn' }, t('ord.onlyBackorder')) : null,
    o.status === 'expired' ? h('div', { class: 'notice bad' }, t('ord.expiredNote')) : null,
    o.source === 'backorder' ? h('div', { class: 'notice ok' }, t('ord.fromBackorder', { code: o.source_code || '' })) : null,
    h('div', { class: 'grid g2' },
      h('div', { class: 'card' }, h('div', { class: 'row between' }, h('h2', {}, o.code), badge('order', o.status)),
        h('dl', { class: 'kv' }, h('dt', {}, t('ord.customer')), h('dd', {}, customerLabel(o)), staff ? [h('dt', {}, t('ord.by')), h('dd', {}, o.creator_name)] : null,
          h('dt', {}, t('ord.created')), h('dd', {}, fmtDateTime(o.created_at)), o.note ? [h('dt', {}, t('ord.note')), h('dd', {}, o.note)] : null)),
      h('div', { class: 'card' }, c ? [h('div', { class: 'muted' }, t('ord.expiresIn')), h('div', { class: 'countdown ' + (c.soon ? 'soon' : ''), style: { fontSize: '34px' } }, c.text), h('div', { class: 'muted small' }, fmtDateTime(o.expires_at))] :
        [h('div', { class: 'muted' }, t('ord.net')), h('div', { style: { fontSize: '30px', fontWeight: 800 } }, money(o.net_p))])),
    h('div', { class: 'card flush' }, lines, h('div', { style: { padding: '14px 18px' } }, h('div', { class: 'sum num' },
      o.charges.length ? [h('div', {}, h('span', {}, t('chg.goods')), h('span', {}, money(o.goods_p))), o.charges.map(c => h('div', {}, h('span', {}, c.description || t('chg.' + c.kind)), h('span', {}, money(c.amount_p))))] : null,
      h('div', {}, h('span', {}, t('ord.net')), h('span', {}, money(o.net_p))), vatOn ? h('div', {}, h('span', {}, t('ord.vat')), h('span', {}, money(o.vat_p))) : null,
      h('div', { class: 'grand' }, h('span', {}, t('ord.total')), h('span', {}, money(o.total_p)))))), bo));
}
