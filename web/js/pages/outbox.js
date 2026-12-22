// Outbound email / WhatsApp queue. Admin only.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDateTime, empty, clear, spinner } from '../ui.js';

const STATUSES = ['', 'queued', 'sent', 'failed', 'expired'], TONE = { queued: 'warn', sent: 'ok', failed: 'bad', expired: '' };

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.outbox'));
  const st = { status: '', channel: '' };
  const top = h('div', { class: 'stack' }), list = h('div', {});
  view.append(h('div', { class: 'stack' }, top, list));

  async function draw() {
    clear(list).append(spinner());
    const q = new URLSearchParams(); if (st.status) q.set('status', st.status); if (st.channel) q.set('channel', st.channel);
    let d;
    try { d = await api.get('/admin/outbox?' + q); } catch (e) { clear(list).append(h('div', { class: 'notice bad' }, errMsg(e))); return; }
    const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v));
    const chan = (name, ok) => h('div', { class: 'tile ' + (ok ? 'ok' : 'warn') }, h('div', { class: 'k' }, t('ob.ch_' + name)), h('div', { class: 'v', style: { fontSize: '1rem' } }, ok ? t('ob.configured') : t('ob.notConfigured')));
    clear(top).append(
      h('div', { class: 'grid g2' }, chan('email', d.email_configured), chan('whatsapp', d.whatsapp_configured)),
      (!d.email_configured || !d.whatsapp_configured) ? h('div', { class: 'notice warn' }, t('ob.envHelp')) : null,
      h('div', { class: 'grid g3' }, tile(t('ob.st_queued'), d.counts.queued, d.counts.queued ? 'warn' : ''), tile(t('ob.st_sent'), d.counts.sent), tile(t('ob.st_failed'), d.counts.failed, d.counts.failed ? 'bad' : '')),
      h('div', { class: 'row' },
        btn(t('ob.dispatch'), { onclick: async () => { try { const r = await api.post('/admin/outbox/dispatch', {}); toast(t('ob.dispatched', r), 'ok'); draw(); } catch (e) { toast(errMsg(e), 'bad'); } } }),
        d.email_configured ? btn(t('ob.testEmail'), { onclick: () => test('email') }) : null,
        d.whatsapp_configured ? btn(t('ob.testWa'), { onclick: () => test('whatsapp') }) : null),
      h('div', { class: 'chips' }, STATUSES.map(s => h('button', { class: 'chip ' + (st.status === s ? 'on' : ''), onclick: () => { st.status = s; draw(); } }, s ? t('ob.st_' + s) : t('common.all')))),
      h('div', { class: 'chips' }, ['', 'email', 'whatsapp'].map(c => h('button', { class: 'chip ' + (st.channel === c ? 'on' : ''), onclick: () => { st.channel = c; draw(); } }, c ? t('ob.ch_' + c) : t('common.all')))));
    clear(list).append(h('div', { class: 'card flush' }, d.items.length ? table([
      { label: t('common.date'), render: m => fmtDateTime(m.created_at) },
      { label: t('ob.channel'), render: m => t('ob.ch_' + m.channel) },
      { label: t('ob.to'), render: m => h('span', { dir: 'ltr' }, m.to_addr) },
      { label: t('ob.subject'), render: m => h('div', {}, h('b', {}, m.subject || '—'), m.last_error ? h('div', { class: 'muted small' }, m.last_error) : null) },
      { label: t('common.status'), render: m => pill(t('ob.st_' + m.status), TONE[m.status]) },
      { label: t('ob.attempts'), render: m => m.attempts, align: 'end', cls: 'num' },
      { label: '', render: m => h('div', { class: 'row' }, btn(t('common.view'), { small: true, onclick: () => view_(m) }),
        ['failed', 'expired'].includes(m.status) ? btn(t('ob.retry'), { small: true, onclick: async () => { try { await api.post('/admin/outbox/' + m.id + '/retry', {}); draw(); } catch (e) { toast(errMsg(e), 'bad'); } } }) : null) },
    ], d.items) : empty('📭', t('ob.none'))));
  }
  async function test(channel) {
    try { const r = await api.post('/admin/outbox/test', { channel }); toast(t('ob.dispatched', r), r.sent ? 'ok' : 'bad'); draw(); } catch (e) { toast(errMsg(e), 'bad'); }
  }
  function view_(m) {
    modal({ title: m.subject || t('nav.outbox'), body: h('div', { class: 'stack' }, h('div', { class: 'muted small' }, t('ob.ch_' + m.channel), ' → ', h('span', { dir: 'ltr' }, m.to_addr)),
      h('pre', { style: { whiteSpace: 'pre-wrap', margin: 0, fontFamily: 'inherit' } }, m.body)), footer: close => [btn(t('common.close'), { onclick: close })] });
  }
  draw();
}
