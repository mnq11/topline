// Connections: API keys for reporting tools and sensors, exports for accounting packages, and the data-quality check.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, confirmBox, fmtDateTime, empty, clear, spinner, svg } from '../ui.js';
import { formModal } from '../forms.js';

const SEV = { bad: 'bad', warn: 'warn', info: '' };

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.integrations'));
  const admin = ctx.S.user.role === 'admin';
  const TABS = admin ? ['quality', 'exports', 'import', 'keys'] : ['quality', 'exports'];
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'quality' };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());
  const dl = (href, label) => h('a', { class: 'btn', href: '/api/v1' + href, download: '' }, svg('download'), label);

  async function draw() {
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('int.tab_' + k))));
    clear(body).append(spinner());
    try { await ({ quality, exports: exportsTab, import: importTab, keys })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  // ------------------------------------------------------------ data quality
  async function quality() {
    const r = await api.get('/integrations/data-quality');
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: r.problems ? 'notice warn' : 'notice' }, r.problems ? t('int.dqProblems', { n: r.problems }) : t('int.dqClean')),
      ...r.checks.map(c => h('div', { class: 'card', style: { padding: '10px 14px' } },
        h('div', { class: 'row between' }, h('div', {}, h('b', {}, t('int.dq_' + c.key)), h('div', { class: 'muted small' }, t('int.dqh_' + c.key))), pill(c.count ? String(c.count) : '✓', c.count ? SEV[c.severity] : 'ok')),
        c.count ? h('div', { class: 'muted small', style: { marginTop: '6px' } }, c.examples.map(e => Object.values(e).join(' · ')).join('  |  ') + (c.count > c.examples.length ? '  …' : '')) : null))));
  }

  // ------------------------------------------------------------ exports
  async function exportsTab() {
    const from = h('input', { type: 'date' }), to = h('input', { type: 'date' }), xs = h('input', { value: '200', style: { width: '6rem' } }), xp = h('input', { value: '300', style: { width: '6rem' } });
    const q = () => '?' + [from.value && 'from=' + from.value, to.value && 'to=' + to.value].filter(Boolean).join('&');
    const inv0 = await api.get('/invoices'), invs = Array.isArray(inv0) ? inv0 : (inv0.items || []);
    const sel = h('select', {}, invs.slice(0, 60).map(i => h('option', { value: i.id }, `${i.code} · ${i.customer_business || i.customer_name || ''}`)));
    const go = h('a', { class: 'btn', href: '#', onclick: e => { if (!sel.value) { e.preventDefault(); return; } go.href = '/api/v1/integrations/ubl/' + sel.value; } }, svg('download'), 'UBL XML');
    go.setAttribute('download', '');
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'notice' }, t('int.exportNote')),
      h('div', { class: 'card', style: { padding: '12px 14px' } }, h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '10px' } },
        h('label', { class: 'row', style: { gap: '6px' } }, t('int.from'), from), h('label', { class: 'row', style: { gap: '6px' } }, t('int.to'), to))),
      h('div', { class: 'card', style: { padding: '12px 14px' } }, h('h3', { style: { marginTop: 0 } }, 'Xero'),
        h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '10px' } },
          h('label', { class: 'row', style: { gap: '6px' } }, t('int.salesCode'), xs), h('label', { class: 'row', style: { gap: '6px' } }, t('int.billsCode'), xp)),
        h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '8px', marginTop: '10px' } },
          h('a', { class: 'btn', href: '#', onclick: e => { e.currentTarget.href = '/api/v1/integrations/export/xero-sales' + q() + (q() ? '&' : '?') + 'account=' + encodeURIComponent(xs.value); } }, svg('download'), t('int.xeroSales')),
          h('a', { class: 'btn', href: '#', onclick: e => { e.currentTarget.href = '/api/v1/integrations/export/xero-bills' + q() + (q() ? '&' : '?') + 'account=' + encodeURIComponent(xp.value); } }, svg('download'), t('int.xeroBills')))),
      h('div', { class: 'card', style: { padding: '12px 14px' } }, h('h3', { style: { marginTop: 0 } }, 'QuickBooks'),
        h('a', { class: 'btn', href: '#', onclick: e => { e.currentTarget.href = '/api/v1/integrations/export/quickbooks-sales' + q(); } }, svg('download'), t('int.qbSales'))),
      h('div', { class: 'card', style: { padding: '12px 14px' } }, h('h3', { style: { marginTop: 0 } }, t('int.ubl')), h('div', { class: 'muted small' }, t('int.uble')),
        h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '8px', marginTop: '8px' } }, sel, go))));
  }

  // ------------------------------------------------------------ import wizard
  async function importTab() {
    const kinds = ['customers', 'suppliers', 'opening_stock'];
    st.kind = st.kind || 'customers';
    const out = h('div', {}), file = h('input', { type: 'file', accept: '.csv,text/csv', hidden: true, onchange: async e => {
      const f = e.target.files[0]; if (!f) return;
      st.csv = await f.text(); st.name = f.name; e.target.value = ''; await check();
    } });
    async function check() {
      clear(out).append(spinner());
      try {
        const r = await api.post(`/import/${st.kind}/preview`, { csv: st.csv });
        clear(out).append(h('div', { class: 'stack' },
          h('div', { class: r.errors ? 'notice bad' : 'notice' }, r.errors ? t('int.impErrors', { n: r.errors, total: r.total }) : t('int.impReady', { n: r.total })),
          h('div', { class: 'card flush' }, table([{ label: '#', render: x => x.line }, ...r.columns.map(c => ({ label: c, render: x => x.data[c] || '' })),
            { label: t('common.status'), render: x => x.errors.length ? h('span', { class: 'bad' }, x.errors.map(e => t('err.' + e)).join(', ')) : pill('✓', 'ok') }], r.rows)),
          r.truncated ? h('div', { class: 'muted small' }, t('int.impTruncated')) : null,
          h('div', { class: 'row' }, btn(t('int.impApply', { n: r.ok }), { kind: 'primary', disabled: !!r.errors, onclick: async () => {
            try { const x = await api.post(`/import/${st.kind}/apply`, { csv: st.csv }); toast(t('int.impDone', { n: x.imported }), 'ok'); st.csv = null; clear(out); draw(); } catch (e) { toast(errMsg(e), 'bad'); }
          } }), btn(t('common.cancel'), { onclick: () => { st.csv = null; clear(out); } }))));
      } catch (e) { clear(out).append(h('div', { class: 'notice bad' }, errMsg(e))); }
    }
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'notice' }, t('int.impNote')),
      h('div', { class: 'chips' }, kinds.map(k => h('button', { class: 'chip ' + (st.kind === k ? 'on' : ''), onclick: () => { st.kind = k; st.csv = null; importTab(); } }, t('int.imp_' + k)))),
      h('div', { class: 'muted small' }, t('int.impHint_' + st.kind)),
      h('div', { class: 'row', style: { gap: '8px', flexWrap: 'wrap' } }, dl(`/import/${st.kind}/template`, t('int.impTemplate')), btn(t('int.impChoose'), { icon: 'upload', kind: 'primary', onclick: () => file.click() }), file),
      out));
  }

  // ------------------------------------------------------------ API keys
  async function keys() {
    const r = await api.get('/integrations/keys');
    const origin = location.origin;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'notice' }, t('int.keysNote')),
      h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, t('int.tab_keys')), btn(t('int.newKey'), { kind: 'primary', icon: 'plus', onclick: newKey })),
      r.items.length ? h('div', { class: 'card flush' }, table([
        { label: t('hr.name'), render: k => h('div', {}, h('b', {}, k.name), h('div', { class: 'muted small' }, k.prefix + '…')) },
        { label: t('int.scopes'), render: k => k.scopes.split(',').map(s => pill(t('int.scope_' + s))) },
        { label: t('int.lastUsed'), render: k => k.last_used_at ? fmtDateTime(k.last_used_at) : '—' },
        { label: t('common.status'), render: k => k.revoked_at ? pill(t('int.revoked'), 'bad') : pill(t('int.active'), 'ok') },
        { label: '', render: k => k.revoked_at ? null : btn(t('int.revoke'), { small: true, onclick: async () => { if (await confirmBox(k.name, { danger: true, okLabel: t('int.revoke') })) { await api.del('/integrations/keys/' + k.id); toast(t('common.saved'), 'ok'); draw(); } } }) }], r.items)) : empty('🔑', t('int.noKeys')),
      h('div', { class: 'card', style: { padding: '12px 14px' } }, h('h3', { style: { marginTop: 0 } }, t('int.howTo')),
        h('div', { class: 'muted small', style: { direction: 'ltr', textAlign: 'left', whiteSpace: 'pre-wrap', fontFamily: 'monospace' } },
          `Authorization: Bearer <key>\nGET  ${origin}/api/v1/bi/${r.datasets.join('|')}?since=2026-01-01&format=csv\nPOST ${origin}/api/v1/ingest/temperature  {"zone":"Chiller","temp_c":3.4}`))));
  }

  function newKey() {
    formModal({ title: t('int.newKey'), fields: [
      { key: 'name', label: t('hr.name'), required: true, hint: t('int.nameHint') },
      { key: 'bi', label: t('int.scope_bi'), type: 'checkbox', value: true }, { key: 'ingest', label: t('int.scope_ingest'), type: 'checkbox', value: false }],
    onSave: async d => {
      const r = await api.post('/integrations/keys', { name: d.name, scopes: ['bi', 'ingest'].filter(s => d[s]) });
      closeModals(); draw();
      const box = h('input', { readonly: true, value: r.key, style: { direction: 'ltr', fontFamily: 'monospace' }, onfocus: e => e.target.select() });
      import('../ui.js').then(({ modal }) => modal({ title: r.name, body: h('div', { class: 'stack' }, h('div', { class: 'notice warn' }, t('int.copyOnce')), box), footer: close => [btn(t('common.close'), { kind: 'primary', onclick: close })] }));
    } });
  }

  await draw();
}
