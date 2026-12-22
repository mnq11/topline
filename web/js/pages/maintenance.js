// Assets, preventive maintenance and work orders with SLA deadlines.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, fmtDateTime, empty, clear, spinner, money } from '../ui.js';
import { formModal } from '../forms.js';

const PRI = ['urgent', 'high', 'normal', 'low'], CATS = ['chiller', 'forklift', 'racking', 'scales', 'vehicle_equipment', 'it', 'building', 'other'], TONE = { urgent: 'bad', high: 'warn', normal: '', low: '' };
const opts = (list, pre) => list.map(v => ({ value: v, label: t(pre + v) }));
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.maintenance'));
  const role = ctx.S.user.role, admin = role === 'admin', canWork = ['admin', 'warehouse'].includes(role), canMoney = ['admin', 'accountant'].includes(role);
  const st = { tab: ['orders', 'assets'].includes(params.parts[1]) ? params.parts[1] : 'orders', filter: 'open' };
  const top = h('div', {}), tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, tabs, body));
  let assets = [], vehicles = [];
  const act = async (fn, msg) => { try { await fn(); if (msg) toast(msg, 'ok'); return true; } catch (e) { toast(errMsg(e), 'bad'); return false; } };

  async function loadRefs() {
    if (!canWork) return;
    const [a, v] = await Promise.all([api.get('/maintenance/assets'), api.get('/vehicles?all=1').catch(() => [])]);
    assets = a; vehicles = v;
  }
  async function draw() {
    const s = await api.get('/maintenance/summary');
    clear(top).append(h('div', { class: 'grid g3' }, tile(t('mt.open'), s.opened + s.in_progress, s.urgent ? 'warn' : ''), tile(t('mt.overdue'), s.overdue, s.overdue ? 'bad' : 'ok'), tile(t('mt.inRepair'), s.assets_in_repair, s.assets_in_repair ? 'warn' : '')));
    clear(tabs).append(...['orders', 'assets'].map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('mt.tab_' + k))));
    clear(body).append(spinner());
    try { await (st.tab === 'orders' ? orders : assetsTab)(); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  async function orders() {
    const q = st.filter === 'open' ? '?open=1' : st.filter === 'done' ? '?status=done' : '';
    const list = await api.get('/maintenance/work-orders' + q);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('div', { class: 'chips' }, ['open', 'done', 'all'].map(f => h('button', { class: 'chip ' + (st.filter === f ? 'on' : ''), onclick: () => { st.filter = f; draw(); } }, t('mt.f_' + f)))),
        canWork ? btn(t('mt.newOrder'), { kind: 'primary', onclick: () => orderForm() }) : null),
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('ord.code'), render: w => h('b', {}, w.code) },
        { label: t('mt.title'), render: w => h('div', {}, w.title, h('div', { class: 'muted small' }, w.asset_name || w.vehicle_plate || '')) },
        { label: t('mt.priority'), render: w => pill(t('mt.p_' + w.priority), TONE[w.priority]) },
        { label: t('common.status'), render: w => pill(t('mt.st_' + w.status), w.overdue ? 'bad' : w.status === 'done' ? 'ok' : '') },
        { label: t('mt.due'), render: w => h('span', { style: w.overdue ? { color: 'var(--bad)', fontWeight: 600 } : {} }, fmtDateTime(w.due_at)) },
        { label: t('mt.assigned'), render: w => w.assigned_name || '—' },
      ], list, { onRow: w => orderModal(w.id) }) : empty('🛠️', t('mt.noOrders')))));
  }

  async function assetsTab() {
    const list = await api.get('/maintenance/assets');
    clear(body).append(h('div', { class: 'stack' },
      admin ? h('div', { class: 'row' }, btn(t('mt.addAsset'), { kind: 'primary', onclick: () => assetForm() })) : null,
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('ord.code'), render: a => a.code }, { label: t('mt.asset'), render: a => h('b', {}, a.name) }, { label: t('fl.kind'), render: a => t('mt.c_' + a.category) },
        { label: t('wh.title'), render: a => a.warehouse_name || '—' },
        { label: t('common.status'), render: a => pill(t('mt.as_' + a.status), a.status === 'repair' ? 'bad' : a.status === 'retired' ? '' : 'ok') },
        { label: t('mt.nextService'), render: a => a.next_service ? fmtDate(a.next_service) : '—' },
        { label: t('mt.openOrders'), render: a => a.open_orders || '—', align: 'end', cls: 'num' },
      ], list, { onRow: a => assetModal(a.id) }) : empty('🏭', t('mt.noAssets')))));
  }

  function orderForm(preset = {}) {
    formModal({ title: t('mt.newOrder'), fields: [
      { key: 'title', label: t('mt.title'), required: true, span: true, value: preset.title },
      { key: 'asset_id', label: t('mt.asset'), type: 'select', options: assets.filter(a => a.status !== 'retired').map(a => ({ value: a.id, label: `${a.code} · ${a.name}` })), value: preset.asset_id },
      { key: 'vehicle_id', label: t('fl.vehicle'), type: 'select', options: vehicles.map(v => ({ value: v.id, label: `${v.plate} · ${v.name}` })) },
      { key: 'priority', label: t('mt.priority'), type: 'select', options: opts(PRI, 'mt.p_'), value: 'normal' },
      { key: 'due_at', label: t('mt.dueDate'), type: 'date', hint: t('mt.slaHint') },
      { key: 'description', label: t('ord.note'), type: 'textarea', span: true },
      { key: 'take_offline', label: t('mt.takeOffline'), type: 'checkbox', span: true }],
    onSave: async d => { await api.post('/maintenance/work-orders', d); toast(t('common.saved'), 'ok'); st.tab = 'orders'; draw(); } });
  }

  async function orderModal(id) {
    const w = await api.get('/maintenance/work-orders/' + id);
    const reload = () => { document.querySelector('.modal-bg')?.remove(); draw(); };
    const open = ['open', 'in_progress'].includes(w.status);
    modal({
      title: `${w.code} · ${w.title}`,
      body: h('div', { class: 'stack' },
        h('div', { class: 'chips' }, pill(t('mt.p_' + w.priority), TONE[w.priority]), pill(t('mt.st_' + w.status), w.overdue ? 'bad' : ''), w.sla_breached ? pill(t('mt.slaBreached'), 'bad') : null),
        h('div', { class: 'muted' }, [w.asset_name, w.vehicle_plate].filter(Boolean).join(' · ') || '—'),
        w.description ? h('p', {}, w.description) : null,
        h('div', { class: 'grid g2 small' }, kv(t('mt.due'), fmtDateTime(w.due_at)), kv(t('mt.assigned'), w.assigned_name || '—'), kv(t('mt.requestedBy'), w.requested_name || t('mt.auto')),
          w.completed_at ? kv(t('mt.completed'), fmtDateTime(w.completed_at)) : null, w.status === 'done' && canMoney ? kv(t('fl.cost'), money(w.cost_p)) : null),
        w.resolution ? h('div', { class: 'notice' }, h('b', {}, t('mt.resolution') + ': '), w.resolution) : null),
      footer: close => canWork ? [
        w.status === 'open' ? btn(t('mt.start'), { kind: 'primary', onclick: async () => { if (await act(() => api.post(`/maintenance/work-orders/${id}/start`, {}), t('common.saved'))) { close(); draw(); } } }) : null,
        open ? btn(t('mt.complete'), { kind: 'primary', onclick: () => { close(); completeForm(w, reload); } }) : null,
        open ? btn(t('mt.cancel'), { kind: 'danger', onclick: async () => { if (await confirmBox(t('mt.cancelAsk'), { danger: true })) { await act(() => api.post(`/maintenance/work-orders/${id}/cancel`, {}), t('common.saved')); close(); draw(); } } }) : null,
        !open ? btn(t('mt.reopen'), { onclick: async () => { await act(() => api.post(`/maintenance/work-orders/${id}/reopen`, {}), t('common.saved')); close(); draw(); } }) : null,
        btn(t('common.close'), { onclick: close })] : [btn(t('common.close'), { onclick: close })],
    });
  }
  const kv = (k, v) => h('div', {}, h('div', { class: 'muted' }, k), h('div', {}, v));
  function completeForm(w, done) {
    formModal({ title: `${t('mt.complete')} · ${w.code}`, fields: [{ key: 'resolution', label: t('mt.resolutionAsk'), type: 'textarea', span: true, required: true }, { key: 'cost_p', label: t('fl.cost'), type: 'money' }],
      onSave: async d => { await api.post(`/maintenance/work-orders/${w.id}/complete`, d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  function assetForm(a) {
    const f = (key, label, type, extra) => Object.assign({ key, label, type: type || 'text', value: a ? a[key] : '' }, extra);
    formModal({ title: a ? t('mt.editAsset') : t('mt.addAsset'), wide: true, fields: [
      f('name', t('mt.asset'), 'text', { required: true }), f('category', t('fl.kind'), 'select', { options: opts(CATS, 'mt.c_'), value: a ? a.category : 'other' }),
      f('serial_no', t('mt.serial')), f('supplier', t('fl.supplier')), f('purchase_date', t('mt.purchased'), 'date'), f('cost_p', t('fl.cost'), 'money'), f('warranty_until', t('mt.warranty'), 'date'),
      ...(a ? [f('status', t('common.status'), 'select', { options: opts(['active', 'repair', 'retired'], 'mt.as_'), value: a.status })] : []), f('notes', t('ord.note'), 'text', { span: true })],
    onSave: async d => { if (a) await api.put('/maintenance/assets/' + a.id, d); else await api.post('/maintenance/assets', d); toast(t('common.saved'), 'ok'); st.tab = 'assets'; draw(); } });
  }

  async function assetModal(id) {
    const a = await api.get('/maintenance/assets/' + id);
    modal({
      title: `${a.code} · ${a.name}`, wide: true,
      body: h('div', { class: 'stack' },
        h('div', { class: 'chips' }, pill(t('mt.c_' + a.category)), pill(t('mt.as_' + a.status), a.status === 'repair' ? 'bad' : a.status === 'retired' ? '' : 'ok'), a.warranty_until ? pill(t('mt.warranty') + ' ' + fmtDate(a.warranty_until)) : null),
        canMoney ? h('div', { class: 'grid g3' }, tile(t('mt.maintCost'), money(a.maintenance_cost_p)), tile(t('fl.cost'), a.cost_p == null ? '—' : money(a.cost_p)), tile(t('mt.purchased'), fmtDate(a.purchase_date))) : null,
        h('h3', {}, t('mt.schedules')),
        a.schedules.length ? h('div', { class: 'card flush' }, table([
          { label: t('mt.title'), render: s => s.title }, { label: t('mt.every'), render: s => t('mt.days', { n: s.every_days }) }, { label: t('mt.nextService'), render: s => fmtDate(s.next_due) },
          { label: '', render: s => admin ? btn(s.active ? t('mt.pause') : t('mt.resume'), { small: true, onclick: async () => { await act(() => api.put('/maintenance/schedules/' + s.id, { active: !s.active })); document.querySelector('.modal-bg')?.remove(); assetModal(id); } }) : (s.active ? '' : pill(t('mt.paused'))) }], a.schedules)) : h('div', { class: 'muted' }, t('mt.noSchedules')),
        a.orders.length ? h('div', {}, h('h3', {}, t('mt.tab_orders')), h('div', { class: 'card flush' }, table([{ label: t('ord.code'), render: w => w.code }, { label: t('mt.title'), render: w => w.title }, { label: t('common.status'), render: w => pill(t('mt.st_' + w.status), w.overdue ? 'bad' : '') }], a.orders.slice(0, 8)))) : null),
      footer: close => [
        admin ? btn(t('mt.addSchedule'), { onclick: () => { close(); scheduleForm(a); } }) : null,
        canWork ? btn(t('mt.newOrder'), { onclick: () => { close(); orderForm({ asset_id: a.id }); } }) : null,
        admin ? btn(t('common.edit'), { onclick: () => { close(); assetForm(a); } }) : null, btn(t('common.close'), { onclick: close })],
    });
  }
  function scheduleForm(a) {
    formModal({ title: `${t('mt.addSchedule')} · ${a.name}`, fields: [
      { key: 'title', label: t('mt.title'), required: true, span: true }, { key: 'every_days', label: t('mt.everyDays'), type: 'number', min: 1, value: 90 },
      { key: 'next_due', label: t('mt.firstDue'), type: 'date' }, { key: 'priority', label: t('mt.priority'), type: 'select', options: opts(PRI, 'mt.p_'), value: 'normal' }],
    onSave: async d => { await api.post(`/maintenance/assets/${a.id}/schedules`, d); toast(t('common.saved'), 'ok'); draw(); } });
  }
  await loadRefs();
  draw();
}
