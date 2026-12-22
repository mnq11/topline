// System: audit log, backups, server health. Admin only.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, fmtDateTime, empty, clear, spinner } from '../ui.js';

const TABS = ['audit', 'backups', 'health'];
const kb = n => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.system'));
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'audit', action: '', q: '' };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  const drawTabs = () => clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('sy.tab_' + k))));
  async function draw() {
    drawTabs(); clear(body).append(spinner());
    try { await ({ audit, backups, health })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }
  const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.1rem' } }, v));

  async function audit() {
    const q = new URLSearchParams({ limit: '200' }); if (st.action) q.set('action', st.action); if (st.q) q.set('q', st.q);
    const { items } = await api.get('/admin/audit?' + q);
    const act = h('input', { placeholder: t('sy.actionHint'), dir: 'ltr', value: st.action, onchange: e => { st.action = e.target.value.trim(); draw(); } });
    const txt = h('input', { placeholder: t('common.search'), value: st.q, onchange: e => { st.q = e.target.value.trim(); draw(); } });
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row' }, act, txt, h('a', { class: 'btn', href: '/api/v1/admin/audit?format=csv&' + q, download: '' }, t('common.export'))),
      h('div', { class: 'card flush' }, items.length ? table([
        { label: t('common.date'), render: r => fmtDateTime(r.at) },
        { label: t('sy.actor'), render: r => r.actor_name ? h('span', {}, h('b', {}, r.actor_name), ' ', h('span', { class: 'muted small' }, t('role.' + r.actor_role))) : '—' },
        { label: t('sy.action'), render: r => h('code', { dir: 'ltr' }, r.action) },
        { label: t('sy.entity'), render: r => r.entity ? r.entity + (r.entity_id ? ' #' + r.entity_id : '') : '—' },
        { label: t('sy.detail'), render: r => h('span', { class: 'muted small', dir: 'ltr' }, r.detail && r.detail !== '{}' ? r.detail : '') },
      ], items) : empty('🗒️', t('sy.noAudit')))));
  }

  async function backups() {
    const s = await api.get('/admin/system'), b = s.backup;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'grid g3' }, tile(t('sy.bkEvery'), b.hours ? t('sy.hours', { n: b.hours }) : t('sy.off'), b.hours ? 'ok' : 'warn'), tile(t('sy.bkKeep'), b.keep), tile(t('sy.bkLast'), b.items[0] ? fmtDateTime(b.items[0].at) : '—', b.items[0] ? '' : 'warn')),
      h('div', { class: 'notice' }, t('sy.bkHelp', { dir: b.dir })),
      h('div', { class: 'row' }, btn(t('sy.bkNow'), { kind: 'primary', onclick: async () => { try { await api.post('/admin/backups', {}); toast(t('sy.bkDone'), 'ok'); draw(); } catch (e) { toast(errMsg(e), 'bad'); } } })),
      h('div', { class: 'card flush' }, b.items.length ? table([
        { label: t('sy.file'), render: r => h('code', { dir: 'ltr' }, r.name) }, { label: t('common.date'), render: r => fmtDateTime(r.at) },
        { label: t('sy.size'), render: r => kb(r.bytes), align: 'end', cls: 'num' }], b.items) : empty('💾', t('sy.noBackups')))));
  }

  async function health() {
    const s = await api.get('/admin/system');
    const yes = (v, good) => pill(v ? t('common.yes') : t('common.no'), v === good ? 'ok' : 'warn');
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'grid g3' }, tile(t('sy.mode'), s.production ? t('sy.prod') : t('sy.devMode'), s.production ? 'ok' : 'warn'), tile(t('sy.dbSize'), kb(s.db_bytes)), tile(t('sy.schema'), s.migrations.length + ' (' + s.migrations[s.migrations.length - 1].slice(0, 3) + ')')),
      h('div', { class: 'card' }, h('div', { class: 'stack' },
        h('div', { class: 'row between' }, t('sy.tls'), yes(s.tls, true)),
        h('div', { class: 'row between' }, t('sy.proxy'), yes(s.trust_proxy, true)),
        h('div', { class: 'row between' }, t('sy.devTools'), yes(s.dev, false)),
        h('div', { class: 'row between' }, t('ob.ch_email'), yes(s.outbox.email_configured, true)),
        h('div', { class: 'row between' }, t('ob.ch_whatsapp'), yes(s.outbox.whatsapp_configured, true)),
        h('div', { class: 'row between' }, 'Python / SQLite', h('span', { class: 'muted num' }, s.python + ' / ' + s.sqlite)))),
      h('div', { class: 'grid g3' }, ...Object.entries(s.counts).map(([k, v]) => tile(t('sy.cnt_' + k), v)))));
  }
  draw();
}
