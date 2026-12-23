// Deliveries: dispatch board for admin/warehouse, "my route" cards for drivers.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, fmtDateTime, empty, clear, spinner, money, svg, prodCell, pstack } from '../ui.js';

const TONE = { planned: 'info', out: 'warn', delivered: 'ok', failed: 'bad', cancelled: '' };
const today = () => new Date().toISOString().slice(0, 10);
const addDays = (d, n) => { const x = new Date(d + 'T12:00:00'); x.setDate(x.getDate() + n); return x.toISOString().slice(0, 10); };
const mapLink = a => 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(a);

export default async function (view, params, ctx) {
  const role = ctx.S.user.role, isDriver = role === 'driver', canDispatch = ['admin', 'warehouse'].includes(role);
  ctx.setTitle(isDriver ? t('dl.myRoute') : t('nav.deliveries'));
  const st = { tab: !isDriver && canDispatch && params.parts[1] === 'ready' ? 'ready' : 'day', day: today(), status: '' };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, isDriver ? null : tabs, body));
  let refs = { drivers: [], vehicles: [] };
  const pillOf = s => pill(t('dl.st_' + s), TONE[s]);
  const act = async (fn, msg) => { try { await fn(); if (msg) toast(msg, 'ok'); return true; } catch (e) { toast(errMsg(e), 'bad'); return false; } };
  const timeLabel = d => d.window_from || d.window_to ? `${d.window_from || ''}–${d.window_to || ''}` : '—';

  function drawTabs() {
    const list = canDispatch ? ['day', 'ready', 'history'] : ['day', 'history'];
    clear(tabs).append(...list.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('dl.tab_' + k))));
  }
  async function draw() {
    if (!isDriver) drawTabs();
    clear(body).append(spinner());
    try {
      if (canDispatch && !refs.drivers.length) { const r = await api.get('/deliveries/ready'); refs = { drivers: r.drivers, vehicles: r.vehicles }; }
      await ({ day: dayTab, ready: readyTab, history: historyTab })[st.tab]();
    } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  const dayNav = () => h('div', { class: 'card row daynav' }, btn('', { icon: 'chevL', small: true, aria: t('a11y.prevDay'), onclick: () => { st.day = addDays(st.day, -1); draw(); } }),
    h('input', { type: 'date', dir: 'ltr', 'aria-label': t('a11y.date'), value: st.day, onchange: e => { st.day = e.target.value || today(); draw(); } }),
    btn('', { icon: 'chevR', small: true, aria: t('a11y.nextDay'), onclick: () => { st.day = addDays(st.day, 1); draw(); } }), btn(t('dl.today'), { small: true, onclick: () => { st.day = today(); draw(); } }),
    h('a', { class: 'btn', target: '_blank', href: `/api/v1/deliveries/route-sheet?date=${st.day}` }, svg('print'), t('dl.routeSheet')));

  // ---------------------------------------------------------------- day view
  async function dayTab() {
    const list = (await api.get(`/deliveries?from=${st.day}&to=${st.day}`)).sort((a, b) => (a.driver_name || '').localeCompare(b.driver_name || '') || a.seq - b.seq);
    const done = list.filter(d => d.status === 'delivered').length;
    clear(body).append(h('div', { class: 'stack' }, dayNav(), list.length ? h('div', { class: 'muted' }, t('dl.progress', { done, total: list.length })) : null,
      list.length ? (isDriver ? h('div', { class: 'stack' }, list.map(stopCard)) : h('div', { class: 'card flush' }, deliveryTable(list))) : h('div', { class: 'card' }, empty('🚚', t('dl.none')))));
    if (/^\d+$/.test(params.parts[1] || '') && !st.opened) { st.opened = true; showDetail(+params.parts[1]); }
  }
  const deliveryTable = list => table([
    { label: '#', render: d => d.seq, cls: 'num' }, { label: t('dl.code'), render: d => h('b', {}, d.code) }, { label: t('ord.items'), render: d => pstack(d.thumb_skus) }, { label: t('ord.customer'), render: d => d.customer_name },
    { label: t('dl.address'), render: d => d.ship_to }, { label: t('dl.driver'), render: d => d.driver_name || h('span', { class: 'muted' }, t('dl.unassigned')) },
    { label: t('dl.window'), render: timeLabel, cls: 'num' }, { label: t('common.status'), render: d => pillOf(d.status) }], list, { onRow: d => showDetail(d.id) });

  function stopCard(d) {
    const open = ['planned', 'out'].includes(d.status);
    return h('div', { class: 'card stack' },
      h('div', { class: 'row between' }, h('b', { style: { fontSize: '17px' } }, `${d.seq}. ${d.customer_name}`), pillOf(d.status)), h('div', {}, pstack(d.thumb_skus)),
      h('a', { class: 'taplink', href: mapLink(d.ship_to), target: '_blank', rel: 'noopener' }, '📍 ' + d.ship_to),
      d.contact_phone ? h('a', { class: 'taplink', href: 'tel:' + d.contact_phone.replace(/\s+/g, ''), dir: 'ltr' }, '📞 ' + d.contact_phone) : null,
      h('div', { class: 'muted' }, `${t('dl.window')}: ${timeLabel(d)} · ${d.invoice_code}`), d.note ? h('div', { class: 'notice' }, d.note) : null,
      h('div', { class: 'row' }, btn(t('dl.details'), { small: true, onclick: () => showDetail(d.id) }),
        open && d.status === 'planned' ? btn(t('dl.start'), { kind: 'primary', onclick: async () => { if (await act(() => api.post(`/deliveries/${d.id}/start`, {}))) draw(); } }) : null,
        open ? btn(t('dl.deliver'), { kind: d.status === 'out' ? 'primary' : '', icon: 'check', onclick: () => deliverModal(d) }) : null,
        open ? btn(t('dl.fail'), { kind: 'danger', onclick: () => failModal(d) }) : null));
  }

  // ---------------------------------------------------------------- ready to ship / history
  async function readyTab() {
    const { invoices } = await api.get('/deliveries/ready');
    clear(body).append(h('div', { class: 'card flush' }, invoices.length ? table([
      { label: t('ord.code'), render: i => h('b', {}, i.code) }, { label: t('ord.customer'), render: i => i.customer_name }, { label: t('dl.city'), render: i => i.city || '' },
      { label: t('invoice.issued_on'), render: i => fmtDate(i.issue_date) }, { label: t('invoice.total'), render: i => money(i.total_p), align: 'end', cls: 'num' },
      { label: '', render: i => btn(t('dl.plan'), { small: true, kind: 'primary', onclick: () => planModal(i) }) }], invoices) : empty('✅', t('dl.nothingReady'))));
  }
  async function historyTab() {
    const chips = h('div', { class: 'chips' }, ['', 'delivered', 'failed', 'cancelled', 'open'].map(k => h('button', { class: 'chip ' + (st.status === k ? 'on' : ''), onclick: () => { st.status = k; draw(); } }, k === 'open' ? t('dl.open') : k ? t('dl.st_' + k) : t('common.all'))));
    const list = await api.get('/deliveries' + (st.status ? '?status=' + st.status : ''));
    clear(body).append(h('div', { class: 'stack' }, chips, h('div', { class: 'card flush' }, list.length ? table([
      { label: t('common.date'), render: d => fmtDate(d.scheduled_date) }, { label: t('dl.code'), render: d => h('b', {}, d.code) }, { label: t('ord.customer'), render: d => d.customer_name },
      { label: t('dl.driver'), render: d => d.driver_name || '—' }, { label: t('common.status'), render: d => pillOf(d.status) }], list, { onRow: d => showDetail(d.id) }) : empty('🚚', t('dl.none')))));
  }

  // ---------------------------------------------------------------- dialogs
  const sel = (items, value, label, ph) => h('select', {}, h('option', { value: '' }, ph), items.map(x => h('option', { value: x.id, selected: x.id === value }, label(x))));
  function planModal(inv) {
    const date = h('input', { type: 'date', dir: 'ltr', value: today() }), from = h('input', { type: 'time', dir: 'ltr' }), to = h('input', { type: 'time', dir: 'ltr' }), note = h('input', {});
    const drv = sel(refs.drivers, null, x => x.name, t('dl.unassigned')), veh = sel(refs.vehicles, null, x => `${x.plate} · ${x.name}`, '—');
    modal({ title: `${t('dl.plan')} · ${inv.code}`, body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, inv.customer_name),
      h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('common.date'), date), h('label', { class: 'f' }, t('dl.driver'), drv), h('label', { class: 'f' }, t('dl.windowFrom'), from), h('label', { class: 'f' }, t('dl.windowTo'), to), h('label', { class: 'f' }, t('dl.vehicle'), veh)),
      h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        if (await act(() => api.post('/deliveries', { invoice_id: inv.id, scheduled_date: date.value, driver_id: drv.value || null, vehicle_id: veh.value || null, window_from: from.value, window_to: to.value, note: note.value }), t('common.saved'))) { close(); st.tab = 'day'; st.day = date.value; draw(); } } })] });
  }
  function deliverModal(d) {
    const who = h('input', { placeholder: t('dl.receivedBy') }), note = h('input', { placeholder: t('ord.note') });
    modal({ title: `${t('dl.deliver')} · ${d.code}`, body: h('div', { class: 'stack' }, h('label', { class: 'f' }, t('dl.receivedBy'), who), h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('dl.deliver'), { kind: 'primary', onclick: async () => { if (await act(() => api.post(`/deliveries/${d.id}/deliver`, { received_by: who.value, note: note.value }), t('dl.delivered'))) { close(); document.querySelector('.modal-bg')?.remove(); draw(); } } })] });
  }
  function failModal(d) {
    const why = h('input', { placeholder: t('dl.reason') });
    modal({ title: `${t('dl.fail')} · ${d.code}`, body: h('label', { class: 'f' }, t('dl.reason'), why),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('dl.fail'), { kind: 'danger', onclick: async () => { if (await act(() => api.post(`/deliveries/${d.id}/fail`, { reason: why.value }), t('common.saved'))) { close(); document.querySelector('.modal-bg')?.remove(); draw(); } } })] });
  }
  async function showDetail(id) {
    const d = await api.get('/deliveries/' + id), open = ['planned', 'out'].includes(d.status);
    const edit = canDispatch && open, f = {};
    f.date = h('input', { type: 'date', dir: 'ltr', value: d.scheduled_date, disabled: !edit }); f.from = h('input', { type: 'time', dir: 'ltr', value: d.window_from || '', disabled: !edit }); f.to = h('input', { type: 'time', dir: 'ltr', value: d.window_to || '', disabled: !edit });
    f.seq = h('input', { type: 'number', min: 1, dir: 'ltr', value: d.seq, disabled: !edit }); f.addr = h('input', { value: d.ship_to, disabled: !edit }); f.phone = h('input', { dir: 'ltr', value: d.contact_phone || '', disabled: !edit }); f.note = h('input', { value: d.note || '', disabled: !edit });
    f.drv = sel(refs.drivers, d.driver_id, x => x.name, t('dl.unassigned')); f.drv.disabled = !edit; f.veh = sel(refs.vehicles, d.vehicle_id, x => `${x.plate} · ${x.name}`, '—'); f.veh.disabled = !edit;
    const after = async () => { document.querySelector('.modal-bg')?.remove(); await draw(); };
    modal({ title: `${d.code} · ${d.invoice_code}`, wide: true, body: h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('b', {}, d.customer_name), pillOf(d.status)),
      canDispatch ? h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('common.date'), f.date), h('label', { class: 'f' }, t('dl.stop'), f.seq), h('label', { class: 'f' }, t('dl.windowFrom'), f.from), h('label', { class: 'f' }, t('dl.windowTo'), f.to),
        h('label', { class: 'f' }, t('dl.driver'), f.drv), h('label', { class: 'f' }, t('dl.vehicle'), f.veh), h('label', { class: 'f' }, t('dl.address'), f.addr), h('label', { class: 'f' }, t('dl.phone'), f.phone), h('label', { class: 'f' }, t('ord.note'), f.note))
        : h('div', { class: 'stack' }, h('div', {}, d.ship_to), h('div', { class: 'muted' }, `${t('dl.window')}: ${timeLabel(d)}`), d.note ? h('div', { class: 'notice' }, d.note) : null),
      d.received_by ? h('div', {}, `${t('dl.receivedBy')}: `, h('b', {}, d.received_by)) : null, d.failure_reason ? h('div', { class: 'notice bad' }, d.failure_reason) : null,
      table([{ label: t('inv.product'), render: i => i.sku ? prodCell(i.sku, i.description, null, { size: 'lg', bold: false }) : i.description }, { label: t('ord.qty'), render: i => i.qty, align: 'end', cls: 'num' }], d.items),
      h('div', { class: 'muted small' }, d.events.map(e => `${t('dl.st_' + e.status)} · ${fmtDateTime(e.at)}${e.by_name ? ' · ' + e.by_name : ''}${e.note ? ' — ' + e.note : ''}`).join('  |  '))),
      footer: close => [h('a', { class: 'btn', target: '_blank', href: `/api/v1/deliveries/${d.id}/print` }, svg('print'), t('dl.printNote')),
        edit ? btn(t('common.save'), { onclick: async () => { if (await act(() => api.put('/deliveries/' + d.id, { scheduled_date: f.date.value, window_from: f.from.value, window_to: f.to.value, seq: f.seq.value, driver_id: f.drv.value || null, vehicle_id: f.veh.value || null, ship_to: f.addr.value, contact_phone: f.phone.value, note: f.note.value }), t('common.saved'))) after(); } }) : null,
        open && d.status === 'planned' && (canDispatch || isDriver) ? btn(t('dl.start'), { kind: 'primary', onclick: async () => { if (await act(() => api.post(`/deliveries/${d.id}/start`, {}))) after(); } }) : null,
        open ? btn(t('dl.deliver'), { kind: 'primary', onclick: () => deliverModal(d) }) : null, open ? btn(t('dl.fail'), { onclick: () => failModal(d) }) : null,
        open && canDispatch ? btn(t('dl.cancel'), { kind: 'danger', onclick: async () => { if (await confirmBox(t('dl.cancelAsk'), { danger: true }) && await act(() => api.post(`/deliveries/${d.id}/cancel`, {}))) after(); } }) : null,
        btn(t('common.close'), { onclick: close })] });
  }
  draw();
}
