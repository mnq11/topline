// Cold chain and quality: temperature logs per zone, non-conformances, batch traceability, quarantine and recalls, HACCP report.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, fmtDateTime, empty, clear, spinner, prodCell, pthumb } from '../ui.js';
import { formModal } from '../forms.js';

const TABS = ['zones', 'nc', 'trace', 'haccp'];
const SOURCES = ['temperature', 'receipt', 'customer', 'audit', 'recall', 'other'], SEVS = ['minor', 'major', 'critical'];
const SEV_TONE = { minor: '', major: 'warn', critical: 'bad' };
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));
const kv = (k, v) => h('div', {}, h('div', { class: 'muted' }, k), h('div', {}, v));
const opts = (list, pre) => list.map(v => ({ value: v, label: t(pre + v) }));
const iso = d => d.toISOString().slice(0, 10);

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.quality'));
  const role = ctx.S.user.role, admin = role === 'admin', canWork = ['admin', 'warehouse'].includes(role);
  const today = new Date(), back = new Date(Date.now() - 30 * 864e5);
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'zones', ncFilter: 'open', q: '', from: iso(back), to: iso(today) };
  const top = h('div', {}), tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, tabs, body));
  const act = async (fn, msg) => { try { const r = await fn(); if (msg) toast(msg, 'ok'); return r === undefined ? true : r; } catch (e) { toast(errMsg(e), 'bad'); return false; } };
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    const s = await api.get('/quality/summary');
    clear(top).append(h('div', { class: 'grid g3' },
      tile(t('qa.openNc'), s.nc_open, s.nc_critical ? 'bad' : s.nc_open ? 'warn' : 'ok'),
      tile(t('qa.zonesOut'), s.zones_out + (s.zones_stale ? ` · ${s.zones_stale} ${t('qa.stale')}` : ''), s.zones_out ? 'bad' : s.zones_stale ? 'warn' : 'ok'),
      tile(t('qa.quarantined'), s.quarantined_batches + (s.recalls_active ? ` · ${s.recalls_active} ${t('qa.recalls')}` : ''), s.recalls_active ? 'bad' : s.quarantined_batches ? 'warn' : 'ok')));
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('qa.tab_' + k))));
    clear(body).append(spinner());
    try { await ({ zones, nc, trace, haccp })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  // ------------------------------------------------------------ zones
  async function zones() {
    const list = (await api.get('/quality/zones')).items;
    clear(body).append(h('div', { class: 'stack' },
      admin ? h('div', { class: 'row' }, btn(t('qa.addZone'), { kind: 'primary', onclick: () => zoneForm() })) : null,
      list.length ? h('div', { class: 'grid g2' }, list.map(z => h('div', { class: 'card stack' },
        h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, z.name), pill(`${z.min_c}…${z.max_c} °C`)),
        h('div', { class: 'row between' },
          z.last ? h('div', {}, h('b', { class: 'num', style: { fontSize: '1.6rem', color: z.last.in_range ? 'var(--ok)' : 'var(--bad)' } }, z.last.temp_c.toFixed(1) + ' °C'), h('div', { class: 'muted small' }, fmtDateTime(z.last.logged_at))) : h('div', { class: 'muted' }, t('qa.noReadings')),
          h('div', { class: 'chips' }, z.last && !z.last.in_range ? pill(t('qa.outOfRange'), 'bad') : null, z.stale ? pill(t('qa.overdue'), 'warn') : null, z.open_nc ? pill(`${z.open_nc} NC`, 'warn') : null)),
        h('div', { class: 'row', style: { flexWrap: 'wrap' } },
          canWork ? btn(t('qa.logTemp'), { kind: 'primary', onclick: () => tempForm(z) }) : null, btn(t('qa.history'), { onclick: () => history(z) }),
          admin ? btn(t('common.edit'), { onclick: () => zoneForm(z) }) : null)))) : empty('🌡️', t('qa.noZones'))));
  }
  function zoneForm(z) {
    formModal({ title: z ? t('common.edit') : t('qa.addZone'), fields: [
      { key: 'name', label: t('qa.zone'), value: z && z.name, required: true, span: true },
      { key: 'min_c', label: t('qa.minC'), type: 'number', step: '0.5', min: '-60', value: z ? z.min_c : 0 }, { key: 'max_c', label: t('qa.maxC'), type: 'number', step: '0.5', min: '-60', value: z ? z.max_c : 5 },
      ...(z ? [{ key: 'active', label: t('common.active'), type: 'checkbox', value: !!z.active }] : [])],
    onSave: async d => { const b = { name: d.name, min_c: d.min_c, max_c: d.max_c, active: z ? (d.active ? 1 : 0) : 1 }; if (z) await api.put('/quality/zones/' + z.id, b); else await api.post('/quality/zones', b); toast(t('common.saved'), 'ok'); draw(); } });
  }
  function tempForm(z) {
    formModal({ title: `${t('qa.logTemp')} · ${z.name}`, intro: `${t('qa.allowed')}: ${z.min_c}…${z.max_c} °C`, fields: [
      { key: 'temp_c', label: t('qa.temp'), type: 'number', step: '0.1', min: '-60', required: true }, { key: 'note', label: t('ord.note') }],
    onSave: async d => { if (d.temp_c == null) throw new Error(t('err.invalid_temp')); const r = await api.post(`/quality/zones/${z.id}/temps`, d); toast(r.in_range ? t('qa.inRange') : t('qa.outAlert', { nc: r.non_conformance || '' }), r.in_range ? 'ok' : 'bad'); draw(); } });
  }
  async function history(z) {
    const r = await api.get(`/quality/zones/${z.id}/temps?days=14`);
    modal({ title: `${z.name} · ${t('qa.history')}`, wide: true,
      body: r.logs.length ? h('div', { class: 'card flush' }, table([{ label: t('common.date'), render: l => fmtDateTime(l.logged_at) }, { label: t('qa.temp'), render: l => h('b', { style: { color: l.in_range ? '' : 'var(--bad)' } }, l.temp_c.toFixed(1) + ' °C'), align: 'end', cls: 'num' },
        { label: '', render: l => l.in_range ? '' : pill(t('qa.outOfRange'), 'bad') }, { label: t('qa.by'), render: l => l.by_name || l.source }, { label: t('ord.note'), render: l => l.note || '' }], r.logs)) : empty('🌡️', t('qa.noReadings')),
      footer: close => [btn(t('common.close'), { onclick: close })] });
  }

  // ------------------------------------------------------------ non-conformances
  async function nc() {
    const list = (await api.get('/quality/non-conformances' + (st.ncFilter === 'all' ? '' : '?status=' + st.ncFilter))).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('div', { class: 'chips' }, ['open', 'closed', 'all'].map(f => h('button', { class: 'chip ' + (st.ncFilter === f ? 'on' : ''), onclick: () => { st.ncFilter = f; draw(); } }, t('qa.f_' + f)))),
        canWork ? btn(t('qa.newNc'), { kind: 'primary', onclick: ncForm }) : null),
      h('div', { class: 'card flush' }, list.length ? table([
        { label: t('ord.code'), render: n => h('b', {}, n.code) }, { label: t('qa.severity'), render: n => pill(t('qa.s_' + n.severity), SEV_TONE[n.severity]) },
        { label: t('qa.source'), render: n => t('qa.src_' + n.source) }, { label: t('ord.note'), render: n => h('div', {}, n.description, n.corrective_action ? h('div', { class: 'muted small' }, '→ ' + n.corrective_action) : null) },
        { label: t('common.status'), render: n => pill(t('qa.f_' + n.status), n.status === 'open' ? 'warn' : 'ok') }, { label: t('common.date'), render: n => fmtDate(n.created_at) },
      ], list, { onRow: n => n.status === 'open' && canWork ? ncClose(n) : null }) : empty('✅', t('qa.noNc')))));
  }
  function ncForm() {
    formModal({ title: t('qa.newNc'), fields: [
      { key: 'source', label: t('qa.source'), type: 'select', options: opts(SOURCES.filter(s => s !== 'recall'), 'qa.src_'), value: 'other', required: true }, { key: 'severity', label: t('qa.severity'), type: 'select', options: opts(SEVS, 'qa.s_'), value: 'minor', required: true },
      { key: 'description', label: t('ord.note'), type: 'textarea', span: true, required: true }],
    onSave: async d => { await api.post('/quality/non-conformances', d); toast(t('common.saved'), 'ok'); st.tab = 'nc'; draw(); } });
  }
  function ncClose(n) {
    formModal({ title: `${n.code} · ${t('qa.close')}`, intro: n.description, fields: [{ key: 'corrective_action', label: t('qa.corrective'), type: 'textarea', span: true, required: true, value: n.corrective_action }],
      saveLabel: t('qa.close'), onSave: async d => { await api.post(`/quality/non-conformances/${n.id}/close`, d); toast(t('common.saved'), 'ok'); draw(); } });
  }

  // ------------------------------------------------------------ traceability, quarantine, recalls
  async function trace() {
    const [bs, rc] = await Promise.all([api.get('/quality/batches' + (st.q ? '?q=' + encodeURIComponent(st.q) : '')), api.get('/quality/recalls')]);
    const q = h('input', { type: 'search', value: st.q, placeholder: t('qa.searchBatch'), dir: 'ltr', style: { flex: '1' } });
    q.addEventListener('keydown', e => { if (e.key === 'Enter') { st.q = q.value.trim(); draw(); } });
    clear(body).append(h('div', { class: 'stack' },
      rc.items.filter(r => r.status === 'active').length ? h('div', { class: 'notice bad' }, h('b', {}, t('qa.activeRecalls') + ': '), rc.items.filter(r => r.status === 'active').map(r => h('a', { href: '#', style: { marginInlineEnd: '.75rem' }, onclick: e => { e.preventDefault(); traceModal(r.batch_id); } }, `${r.code} · ${r.product_name} ${r.batch_no}`))) : null,
      h('div', { class: 'row' }, q, btn(t('wo.lookup'), { onclick: () => { st.q = q.value.trim(); draw(); } })),
      h('div', { class: 'card flush' }, bs.items.length ? table([
        { label: t('bt.batch'), render: b => h('b', {}, b.batch_no) }, { label: t('inv.product'), render: b => prodCell(b.sku, b.product_name, b.sku, { size: 'sm' }) },
        { label: t('inv.expiry'), render: b => b.expiry_date ? fmtDate(b.expiry_date) : '—' }, { label: t('wo.qty'), render: b => `${b.qty_remaining}/${b.qty_received}`, align: 'end', cls: 'num' },
        { label: '', render: b => b.recall_active ? pill(t('qa.recall'), 'bad') : b.quarantined ? pill(t('qa.quarantined'), 'warn') : '' },
      ], bs.items, { onRow: b => traceModal(b.id) }) : empty('🔎', t('qa.noBatches')))));
  }
  async function traceModal(id) {
    const r = await api.get(`/quality/batches/${id}/trace`), b = r.batch, activeRecall = r.recalls.find(x => x.status === 'active');
    modal({ title: h('span', { class: 'pc' }, pthumb(b.sku, 'lg'), `${b.batch_no} · ${b.product_name}`), wide: true,
      body: h('div', { class: 'stack' },
        h('div', { class: 'chips' }, b.quarantined ? pill(t('qa.quarantined') + (b.quarantine_reason ? ': ' + b.quarantine_reason : ''), 'bad') : pill(t('qa.released'), 'ok'), activeRecall ? pill(`${t('qa.recall')} ${activeRecall.code}`, 'bad') : null),
        h('div', { class: 'grid g3 small' }, kv(t('inv.expiry'), b.expiry_date ? fmtDate(b.expiry_date) : '—'), kv(t('qa.received'), `${b.qty_received} · ${fmtDate(b.received_at)}`), kv(t('qa.remaining'), `${b.qty_remaining} · ${b.warehouse_name || ''}`),
          kv(t('qa.sold'), r.customers ? `${r.sold_qty} ${t('qa.toCustomers', { n: r.customers })}` : '0'), kv(t('qa.supplier'), (r.source && (r.source.supplier_name || r.source.supplier_ref)) || '—'), kv(t('qa.container'), (r.source && (r.source.container_ref || r.source.container_code)) || '—')),
        h('h3', {}, t('qa.whoGot')),
        r.sales.length ? h('div', { class: 'card flush' }, table([{ label: t('ord.customer'), render: s => s.business_name || s.customer_name }, { label: t('stmt.t_invoice'), render: s => s.invoice_code }, { label: t('common.date'), render: s => fmtDate(s.issue_date) },
          { label: t('wo.qty'), render: s => s.qty, align: 'end', cls: 'num' }, { label: t('qa.returned'), render: s => s.returned_qty || '—', align: 'end', cls: 'num' }, { label: t('nav.deliveries'), render: s => s.delivery_status ? t('dl.st_' + s.delivery_status) : '—' }, { label: t('acc.phone'), render: s => s.phone || '' }], r.sales)) : h('div', { class: 'muted' }, t('qa.noSales'))),
      footer: close => [
        canWork && !b.quarantined && b.qty_remaining > 0 ? btn(t('qa.quarantine'), { onclick: () => { close(); reasonForm(t('qa.quarantine'), t('qa.quarantineHint'), async d => { await api.post(`/quality/batches/${id}/quarantine`, d); toast(t('common.saved'), 'ok'); draw(); }); } }) : null,
        admin && b.quarantined && !activeRecall ? btn(t('qa.release'), { onclick: async () => { if (await confirmBox(t('qa.releaseAsk'), {})) { if (await act(() => api.post(`/quality/batches/${id}/release`, {}), t('common.saved'))) { close(); draw(); } } } }) : null,
        admin && !activeRecall ? btn(t('qa.startRecall'), { kind: 'danger', onclick: () => { close(); reasonForm(t('qa.startRecall'), t('qa.recallHint', { n: r.customers }), async d => { const x = await api.post(`/quality/batches/${id}/recall`, d); toast(t('qa.recallStarted', { n: x.customers_notified }), 'ok'); draw(); }, true); } }) : null,
        admin && activeRecall ? btn(t('qa.closeRecall'), { onclick: () => { close(); reasonForm(t('qa.closeRecall'), t('qa.closeRecallHint'), async d => { await api.post(`/quality/recalls/${activeRecall.id}/close`, { note: d.reason }); toast(t('common.saved'), 'ok'); draw(); }); } }) : null,
        btn(t('common.close'), { onclick: close })] });
  }
  function reasonForm(title, intro, save, danger) {
    formModal({ title, intro, fields: [{ key: 'reason', label: t('qa.reason'), type: 'textarea', span: true, required: true }], saveLabel: title,
      onSave: async d => { if (!d.reason) throw new Error(t('err.invalid_note')); if (danger && !(await confirmBox(t('qa.recallAsk'), { danger: true }))) throw new Error(t('common.cancel')); await save(d); } });
  }

  // ------------------------------------------------------------ HACCP report
  async function haccp() {
    const r = await api.get(`/quality/haccp?from=${st.from}&to=${st.to}`);
    const dIn = k => h('input', { type: 'date', value: st[k], dir: 'ltr', onchange: e => { st[k] = e.target.value; draw(); } });
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between' }, h('div', { class: 'row' }, dIn('from'), dIn('to')), h('a', { class: 'btn', href: `/api/v1/quality/haccp?format=csv&from=${st.from}&to=${st.to}`, download: '' }, t('common.export'))),
      h('div', { class: 'card flush' }, r.zones.length ? table([{ label: t('qa.zone'), render: z => h('b', {}, z.name) }, { label: t('qa.allowed'), render: z => `${z.min_c}…${z.max_c} °C` }, { label: t('qa.readings'), render: z => z.readings, align: 'end', cls: 'num' },
        { label: t('qa.outOfRange'), render: z => z.out_of_range || '—', align: 'end', cls: 'num' }, { label: t('qa.range'), render: z => z.readings ? `${z.lowest}…${z.highest}` : '—', align: 'end', cls: 'num' },
        { label: t('qa.compliance'), render: z => z.compliance_pct == null ? '—' : pill(z.compliance_pct + '%', z.compliance_pct < 95 ? 'bad' : 'ok'), align: 'end' }], r.zones) : empty('🌡️', t('qa.noZones'))),
      h('h3', {}, t('qa.tab_nc')),
      h('div', { class: 'card flush' }, r.non_conformances.length ? table([{ label: t('ord.code'), render: n => n.code }, { label: t('qa.severity'), render: n => pill(t('qa.s_' + n.severity), SEV_TONE[n.severity]) }, { label: t('ord.note'), render: n => n.description },
        { label: t('qa.corrective'), render: n => n.corrective_action || '—' }, { label: t('common.status'), render: n => t('qa.f_' + n.status) }], r.non_conformances) : empty('✅', t('qa.noNc')))));
  }

  draw();
}
