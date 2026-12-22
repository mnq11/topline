// Fleet: vehicles, due dates, fuel, services, daily checks, running costs.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDate, empty, clear, spinner, money } from '../ui.js';
import { formModal } from '../forms.js';

const KINDS = ['van', 'truck', 'car', 'other'], FUELS = ['diesel', 'petrol', 'electric', 'hybrid', 'other'], SVC = ['service', 'mot', 'repair', 'tyres', 'other'];
const opts = (list, pre) => list.map(v => ({ value: v, label: t(pre + v) }));
const today = () => new Date().toISOString().slice(0, 10);
const alertText = a => a.km_left != null
  ? (a.km_left < 0 ? t('fl.kmOver', { n: -a.km_left }) : t('fl.kmLeft', { n: a.km_left }))
  : (a.days_left < 0 ? t('fl.daysOver', { n: -a.days_left }) : t('fl.daysLeft', { n: a.days_left }));
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.fleet'));
  const role = ctx.S.user.role;
  if (role === 'driver') return driverView(view);
  const admin = role === 'admin', money_ = ['admin', 'accountant'].includes(role), canLog = ['admin', 'warehouse'].includes(role);
  const TABS = money_ ? ['vehicles', 'alerts', 'costs'] : ['vehicles', 'alerts'];
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'vehicles', from: new Date(Date.now() - 30 * 864e5).toISOString().slice(0, 10), to: today(), all: false };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  const drawTabs = () => clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('fl.tab_' + k))));
  async function draw() { drawTabs(); clear(body).append(spinner()); try { await ({ vehicles, alerts, costs })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); } }

  async function vehicles() {
    const list = await api.get('/fleet/vehicles?all=' + (st.all ? 1 : 0));
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('label', { class: 'check small' }, h('input', { type: 'checkbox', checked: st.all, onchange: e => { st.all = e.target.checked; draw(); } }), t('fl.showInactive')),
        admin ? btn(t('fl.addVehicle'), { kind: 'primary', onclick: () => vehicleForm() }) : null),
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('fl.vehicle'), render: v => h('div', {}, h('b', {}, v.plate), ' ', v.active ? '' : pill(t('common.inactive'), ''), h('div', { class: 'muted small' }, v.name)) },
        { label: t('fl.odometer'), render: v => v.odometer_km.toLocaleString('en-GB') + ' km', align: 'end', cls: 'num' },
        { label: t('fl.alerts'), render: v => v.overdue ? pill(t('fl.overdueN', { n: v.overdue }), 'bad') : v.alerts ? pill(t('fl.soonN', { n: v.alerts }), 'warn') : pill(t('rc.ok'), 'ok') },
        { label: t('fl.checkToday'), render: v => v.checked_today === null ? '—' : v.checked_today ? pill(t('fl.checkOk'), 'ok') : pill(t('fl.checkDefect'), 'bad') },
        { label: t('fl.openOrders'), render: v => v.open_orders ? h('b', {}, v.open_orders) : '—', align: 'end', cls: 'num' },
      ], list, { onRow: v => vehicleModal(v.id) }) : empty('🚚', t('fl.none')))));
  }

  async function alerts() {
    const { items } = await api.get('/fleet/alerts');
    clear(body).append(h('div', { class: 'card flush' }, items.length ? table([
      { label: t('fl.vehicle'), render: a => h('div', {}, h('b', {}, a.plate), h('div', { class: 'muted small' }, a.name)) },
      { label: t('fl.what'), render: a => t('fl.al_' + a.kind) },
      { label: t('fl.due'), render: a => a.kind === 'service_km' ? Number(a.due).toLocaleString('en-GB') + ' km' : fmtDate(a.due), cls: 'num' },
      { label: t('common.status'), render: a => pill(alertText(a), a.severity === 'overdue' ? 'bad' : 'warn') },
    ], items, { onRow: a => vehicleModal(a.vehicle_id) }) : empty('✅', t('fl.noAlerts'))));
  }

  async function costs() {
    const q = new URLSearchParams({ from: st.from, to: st.to });
    const { items } = await api.get('/fleet/costs?' + q);
    const sum = k => items.reduce((a, r) => a + (r[k] || 0), 0);
    const dIn = k => h('input', { type: 'date', dir: 'ltr', value: st[k], onchange: e => { st[k] = e.target.value; draw(); } });
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row' }, dIn('from'), dIn('to'), h('a', { class: 'btn', href: '/api/v1/fleet/costs?format=csv&' + q, download: '' }, t('common.export'))),
      h('div', { class: 'grid g3' }, tile(t('fl.fuel'), money(sum('fuel_p'))), tile(t('fl.maintenance'), money(sum('service_p') + sum('work_orders_p'))), tile(t('fl.total'), money(sum('total_p')))),
      h('div', { class: 'card flush' }, table([
        { label: t('fl.vehicle'), render: r => h('b', {}, r.plate) },
        { label: t('fl.fuel'), render: r => money(r.fuel_p), align: 'end', cls: 'num' },
        { label: t('fl.maintenance'), render: r => money(r.service_p + r.work_orders_p), align: 'end', cls: 'num' },
        { label: t('fl.total'), render: r => h('b', {}, money(r.total_p)), align: 'end', cls: 'num' },
        { label: t('fl.km'), render: r => r.km.toLocaleString('en-GB'), align: 'end', cls: 'num' },
        { label: t('fl.perKm'), render: r => r.cost_per_km_p == null ? '—' : r.cost_per_km_p.toFixed(0) + 'p', align: 'end', cls: 'num' },
        { label: t('fl.l100'), render: r => r.l_per_100km ?? '—', align: 'end', cls: 'num' },
        { label: t('fl.deliveries'), render: r => r.deliveries, align: 'end', cls: 'num' },
        { label: t('fl.perDelivery'), render: r => r.cost_per_delivery_p == null ? '—' : money(r.cost_per_delivery_p), align: 'end', cls: 'num' },
      ], items))));
  }

  function vehicleForm(v) {
    const f = (key, label, type, extra) => Object.assign({ key, label, type: type || 'text', value: v ? v[key] : '' }, extra);
    formModal({ title: v ? t('fl.editVehicle') : t('fl.addVehicle'), wide: true, fields: [
      f('plate', t('fl.plate'), 'text', { required: true }), f('name', t('fl.name'), 'text', { required: true }),
      f('kind', t('fl.kind'), 'select', { options: opts(KINDS, 'fl.kind_'), value: v ? v.kind : 'van' }), f('fuel_type', t('fl.fuelType'), 'select', { options: opts(FUELS, 'fl.fuel_') }),
      f('make', t('fl.make')), f('model', t('fl.model')), f('year', t('fl.year'), 'number', { min: 1950 }), f('capacity_kg', t('fl.capacity'), 'number'),
      f('mot_due', t('fl.al_mot'), 'date'), f('insurance_due', t('fl.al_insurance'), 'date'), f('tax_due', t('fl.al_tax'), 'date'), f('odometer_km', t('fl.odometer'), 'number'),
      f('service_interval_km', t('fl.intervalKm'), 'number'), f('service_interval_days', t('fl.intervalDays'), 'number'), f('vin', t('fl.vin')), f('notes', t('ord.note')),
      ...(v ? [{ key: 'active', label: t('common.active'), type: 'checkbox', value: !!v.active }] : [])],
    onSave: async d => { if (v) await api.put('/fleet/vehicles/' + v.id, d); else await api.post('/fleet/vehicles', d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  async function vehicleModal(id) {
    const v = await api.get('/fleet/vehicles/' + id);
    const c = v.costs_30d;
    const refresh = () => { document.querySelector('.modal-bg')?.remove(); vehicleModal(id); draw(); };
    modal({
      title: `${v.plate} · ${v.name}`, wide: true,
      body: h('div', { class: 'stack' },
        h('div', { class: 'muted' }, [v.make, v.model, v.year, v.fuel_type && t('fl.fuel_' + v.fuel_type), v.odometer_km.toLocaleString('en-GB') + ' km'].filter(Boolean).join(' · ')),
        v.alerts.length ? h('div', { class: 'chips' }, v.alerts.map(a => pill(`${t('fl.al_' + a.kind)}: ${alertText(a)}`, a.severity === 'overdue' ? 'bad' : 'warn'))) : null,
        money_ ? h('div', { class: 'grid g3' }, tile(t('fl.cost30'), money(c.total_p)), tile(t('fl.perKm'), c.cost_per_km_p == null ? '—' : c.cost_per_km_p.toFixed(0) + 'p'), tile(t('fl.l100'), c.l_per_100km ?? '—')) : null,
        sect(t('fl.checks'), v.checks.slice(0, 5), [{ label: t('common.date'), render: r => fmtDate(r.date) }, { label: t('dl.driver'), render: r => r.driver_name },
          { label: t('common.status'), render: r => r.passed ? pill(t('fl.checkOk'), 'ok') : pill(r.defects || t('fl.checkDefect'), 'bad') }]),
        sect(t('fl.fuelLog'), v.fuel.slice(0, 5), [{ label: t('common.date'), render: r => fmtDate(r.date) }, { label: t('fl.litres'), render: r => r.litres, align: 'end', cls: 'num' },
          ...(money_ ? [{ label: t('fl.cost'), render: r => money(r.cost_p), align: 'end', cls: 'num' }] : []), { label: t('fl.odometer'), render: r => r.odometer_km ?? '—', align: 'end', cls: 'num' }]),
        sect(t('fl.serviceLog'), v.services.slice(0, 5), [{ label: t('common.date'), render: r => fmtDate(r.date) }, { label: t('fl.kind'), render: r => t('fl.svc_' + r.kind) }, { label: t('fl.supplier'), render: r => r.supplier || '—' },
          ...(money_ ? [{ label: t('fl.cost'), render: r => money(r.cost_p), align: 'end', cls: 'num' }] : [])]),
        sect(t('nav.maintenance'), v.orders.slice(0, 5), [{ label: t('ord.code'), render: r => r.code }, { label: t('mt.title'), render: r => r.title }, { label: t('common.status'), render: r => pill(t('mt.st_' + r.status), r.overdue ? 'bad' : '') }])),
      footer: close => [
        canLog ? btn(t('fl.addService'), { onclick: () => { close(); serviceForm(v, refresh); } }) : null,
        btn(t('fl.addFuel'), { onclick: () => { close(); fuelForm(v, refresh); } }),
        btn(t('fl.dailyCheck'), { onclick: () => { close(); checkForm(v, refresh); } }),
        admin ? btn(t('common.edit'), { onclick: () => { close(); vehicleForm(v); } }) : null,
        btn(t('common.close'), { onclick: close })],
    });
  }
  draw();
}

const sect = (title, rows, cols) => rows.length ? h('div', {}, h('h3', {}, title), h('div', { class: 'card flush' }, table(cols, rows))) : null;

function fuelForm(v, done) {
  formModal({ title: `${t('fl.addFuel')} · ${v.plate}`, fields: [
    { key: 'date', label: t('common.date'), type: 'date', value: today() }, { key: 'litres', label: t('fl.litres'), type: 'number', step: '0.1', min: '0.1' },
    { key: 'cost_p', label: t('fl.cost'), type: 'money' }, { key: 'odometer_km', label: t('fl.odometer'), type: 'number', value: v.odometer_km, hint: t('fl.odoHint') }],
  onSave: async d => { await api.post(`/fleet/vehicles/${v.id}/fuel`, d); toast(t('common.saved'), 'ok'); done(); } });
}
function serviceForm(v, done) {
  formModal({ title: `${t('fl.addService')} · ${v.plate}`, fields: [
    { key: 'kind', label: t('fl.kind'), type: 'select', options: opts(SVC, 'fl.svc_'), value: 'service' }, { key: 'date', label: t('common.date'), type: 'date', value: today() },
    { key: 'odometer_km', label: t('fl.odometer'), type: 'number', value: v.odometer_km }, { key: 'cost_p', label: t('fl.cost'), type: 'money' },
    { key: 'supplier', label: t('fl.supplier') }, { key: 'next_mot_due', label: t('fl.nextMot'), type: 'date', hint: t('fl.nextMotHint') }, { key: 'note', label: t('ord.note'), span: true }],
  onSave: async d => { await api.post(`/fleet/vehicles/${v.id}/service`, d); toast(t('common.saved'), 'ok'); done(); } });
}
function checkForm(v, done) {
  formModal({ title: `${t('fl.dailyCheck')} · ${v.plate}`, intro: t('fl.checkHelp'), fields: [
    { key: 'passed', label: t('fl.allGood'), type: 'checkbox', value: true, span: true }, { key: 'defects', label: t('fl.defects'), type: 'textarea', span: true },
    { key: 'odometer_km', label: t('fl.odometer'), type: 'number', value: v.odometer_km }],
  onSave: async d => { const r = await api.post(`/fleet/vehicles/${v.id}/check`, d); toast(r.work_order_id ? t('fl.defectLogged') : t('common.saved'), 'ok'); done(); } });
}

async function driverView(view) {
  const box = h('div', { class: 'stack' });
  view.append(box);
  async function draw() {
    clear(box).append(spinner());
    const { items } = await api.get('/fleet/checks');
    clear(box).append(h('div', { class: 'notice' }, t('fl.driverHelp')), ...items.map(r => h('div', { class: 'card stack' },
      h('div', { class: 'row between' }, h('b', {}, r.plate), r.passed === null ? pill(t('fl.notChecked'), 'warn') : r.passed ? pill(t('fl.checkOk'), 'ok') : pill(t('fl.checkDefect'), 'bad')),
      h('div', { class: 'muted small' }, r.name),
      h('div', { class: 'row' }, btn(t('fl.dailyCheck'), { kind: 'primary', onclick: () => checkForm({ id: r.vehicle_id, plate: r.plate, odometer_km: '' }, draw) }),
        btn(t('fl.addFuel'), { onclick: () => fuelForm({ id: r.vehicle_id, plate: r.plate, odometer_km: '' }, draw) })))));
    if (!items.length) box.append(empty('🚚', t('fl.none')));
  }
  draw().catch(e => clear(box).append(h('div', { class: 'notice bad' }, errMsg(e))));
}
