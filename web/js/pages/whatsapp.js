// WhatsApp inbox: messages that arrived through the webhook, already split into order lines. Staff confirm each one.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDateTime, empty, clear, spinner, prodCell, pthumb } from '../ui.js';
import { formModal } from '../forms.js';

const TONE = { new: 'warn', converted: 'ok', rejected: '', answered: 'info' };
const LINE_TONE = { ok: 'ok', ambiguous: 'warn', unknown: 'bad' };

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.whatsapp'));
  const st = { status: 'new' };
  const top = h('div', {}), body = h('div', {});
  view.append(h('div', { class: 'stack' }, top, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    const s = await api.get('/whatsapp/summary');
    clear(top).append(h('div', { class: 'stack' }, s.configured ? null : h('div', { class: 'notice warn' }, t('wa.notConfigured')), agent(s)));
    clear(body).append(spinner());
    try {
      const list = (await api.get('/whatsapp/messages?status=' + st.status)).items;
      clear(body).append(h('div', { class: 'stack' },
        h('div', { class: 'chips' }, ['new', 'answered', 'converted', 'rejected', ''].map(k => h('button', { class: 'chip ' + (st.status === k ? 'on' : ''), onclick: () => { st.status = k; draw(); } }, k ? t('wa.st_' + k) : t('wo.f_all')))),
        list.length ? h('div', { class: 'card flush' }, table([
          { label: t('wa.from'), render: m => h('div', {}, h('b', {}, m.customer_name || m.from_number), m.customer_name ? h('div', { class: 'muted small' }, m.from_number) : null) },
          { label: t('wa.message'), render: m => h('div', { style: { maxWidth: '360px', whiteSpace: 'pre-wrap' } }, m.body.slice(0, 140)) },
          { label: t('wa.lines'), render: m => { const ok = m.parsed.filter(p => p.status === 'ok').length; return pill(`${ok}/${m.parsed.length}`, m.parsed.length && ok === m.parsed.length ? 'ok' : 'warn'); } },
          { label: t('common.status'), render: m => pill(t('wa.st_' + m.status), TONE[m.status]) },
          { label: t('common.date'), render: m => fmtDateTime(m.received_at) }], list, { onRow: m => open(m.id) })) : empty('💬', t('wa.none'))));
    } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  async function open(id) {
    const [m, summary] = await Promise.all([api.get('/whatsapp/messages/' + id), api.get('/whatsapp/summary')]);
    const isNew = m.status === 'new';
    modal({ title: `${t('nav.whatsapp')} · ${m.customer_name || m.from_number}`, wide: true, body: h('div', { class: 'stack' },
      h('div', { class: 'chips' }, pill(t('wa.st_' + m.status), TONE[m.status]), pill(m.from_number), pill(fmtDateTime(m.received_at))),
      m.customer_name ? null : h('div', { class: 'notice warn' }, t('wa.unknownSender')),
      h('div', { class: 'card', style: { whiteSpace: 'pre-wrap', padding: '10px 12px' } }, m.body),
      h('h3', { style: { margin: 0 } }, t('wa.recognised')),
      m.parsed.length ? h('div', { class: 'card flush' }, table([
        { label: t('wa.line'), render: p => p.raw },
        { label: t('inv.product'), render: p => p.status === 'ok' ? prodCell(p.sku, p.name, p.sku, { size: 'lg' }) : p.status === 'ambiguous' ? h('div', { class: 'row', style: { gap: '6px' } }, p.candidates.map(c => h('span', { class: 'pc', title: c.sku }, pthumb(c.sku, 'lg'), h('small', { dir: 'ltr' }, c.sku)))) : '—' },
        { label: t('ord.qty'), render: p => p.qty, align: 'end', cls: 'num' },
        { label: t('common.status'), render: p => pill(t('wa.l_' + p.status), LINE_TONE[p.status]) }], m.parsed)) : h('div', { class: 'muted' }, t('wa.nothingParsed')),
      m.status === 'converted' ? h('div', { class: 'notice' }, t('wa.convertedTo') + ' ' + (m.reservation_code || '')) : null,
      m.note ? h('div', { class: 'muted' }, m.note) : null, ['new', 'answered'].includes(m.status) ? replyBox(m, summary.sending_configured) : null),
    footer: close => isNew ? [
      btn(t('wa.createOrder'), { kind: 'primary', onclick: () => { close(); convert(m); } }),
      m.customer_name ? null : btn(t('wa.linkCustomer'), { onclick: () => { close(); linkCustomer(m); } }),
      btn(t('wa.reject'), { onclick: () => { close(); reject(m); } }), btn(t('common.close'), { onclick: close })] : [btn(t('common.close'), { onclick: close })] });
  }

  // the enquiry agent: switches and a box to try it without sending anything
  function agent(s) {
    const put = async d => { try { await api.put('/whatsapp/agent', d); toast(t('common.saved'), 'ok'); } catch (e) { toast(errMsg(e), 'bad'); } };
    const q = h('input', { dir: 'auto', placeholder: t('wa.tryPh'), 'aria-label': t('wa.try') }), out = h('div', { class: 'stack', 'aria-live': 'polite' }), who = h('select', { 'aria-label': t('wa.customer') }, h('option', { value: '' }, t('wa.tryUnknown')));
    customerOptions().then(l => who.append(...l.map(c => h('option', { value: c.value }, c.label)))).catch(() => {});
    const ask = async text => {
      if (text) q.value = text;
      if (!q.value.trim()) return q.focus();
      try {
        const r = await api.post('/whatsapp/agent/try', { text: q.value, customer_id: who.value ? +who.value : null });
        clear(out).append(h('div', { class: 'wachat' }, h('div', { class: 'me', dir: 'auto' }, q.value), h('div', { class: 'bot', dir: 'auto' }, r.reply || t(r.intent === 'order' ? 'wa.isOrder' : 'wa.noReply'))), r.reply && !r.sure ? h('div', { class: 'muted small' }, t('wa.notSure')) : '');
      } catch (e) { toast(errMsg(e), 'bad'); }
    };
    q.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); ask(); } });
    return h('div', { class: 'card stack' }, h('div', { class: 'row between' }, h('h2', {}, t('wa.agent')), s.sending_configured ? pill(t('wa.live'), 'ok') : pill(t('wa.notLive'), 'warn')), h('div', { class: 'muted small' }, t('wa.agentHelp')),
      h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: s.agent_on, onchange: e => put({ on: e.target.checked }) }), t('wa.agentOn')), h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: s.agent_prices, onchange: e => put({ prices: e.target.checked }) }), t('wa.agentPrices'))),
      h('h3', { style: { margin: 0 } }, t('wa.try')), h('div', { class: 'chips' }, [t('wa.ex1'), t('wa.ex2'), t('wa.ex3')].map(x => h('button', { class: 'chip', type: 'button', onclick: () => ask(x) }, x))),
      h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } }, q), h('div', { style: { minWidth: '170px' } }, who), btn(t('wa.ask'), { kind: 'primary', onclick: () => ask() })), out);
  }

  // answer by hand, starting from what the agent suggests
  function replyBox(m, sending) {
    const text = h('textarea', { rows: 6, dir: 'auto' }, m.reply || '');
    const send = async manual => {
      try { await api.post(`/whatsapp/messages/${m.id}/reply`, { text: text.value, manual }); toast(t('wa.replied'), 'ok'); closeModals(); draw(); } catch (e) { toast(errMsg(e), 'bad'); }
    };
    const wa = h('a', { class: 'btn', target: '_blank', rel: 'noopener', onclick: () => send(true) }, t('wa.openApp'));
    const link = () => { wa.href = `https://wa.me/${m.from_number.replace(/\D/g, '')}?text=${encodeURIComponent(text.value)}`; };
    text.addEventListener('input', link); link();
    return h('div', { class: 'stack' }, h('h3', { style: { margin: 0 } }, t(m.replied_at ? 'wa.reply' : 'wa.suggested')), text, h('div', { class: 'row' }, sending ? btn(t('wa.sendReply'), { kind: 'primary', onclick: () => send(false) }) : null, wa));
  }

  async function customerOptions() { return (await api.get('/crm/customers')).items.map(c => ({ value: c.id, label: c.business_name || c.name })); }

  async function convert(m) {
    const needCustomer = !m.account_id, okLines = m.parsed.filter(p => p.status === 'ok');
    const options = needCustomer ? await customerOptions() : [];
    formModal({ title: t('wa.createOrder'), intro: okLines.length ? t('wa.convertIntro', { n: okLines.length }) : t('wa.noneRecognised'),
      fields: needCustomer ? [{ key: 'customer_id', label: t('wa.customer'), type: 'select', options, required: true }] : [], saveLabel: t('wa.createOrder'),
      onSave: async d => { const r = await api.post(`/whatsapp/messages/${m.id}/convert`, d); toast(t('wa.created') + ' ' + r.order.code, 'ok'); closeModals(); draw(); } });
  }

  async function linkCustomer(m) {
    const options = await customerOptions();
    formModal({ title: t('wa.linkCustomer'), fields: [{ key: 'customer_id', label: t('wa.customer'), type: 'select', options, required: true }],
      onSave: async d => { await api.put(`/whatsapp/messages/${m.id}/customer`, d); toast(t('common.saved'), 'ok'); closeModals(); draw(); open(m.id); } });
  }

  function reject(m) {
    formModal({ title: t('wa.reject'), fields: [{ key: 'note', label: t('wa.rejectNote'), type: 'textarea' }], saveLabel: t('wa.reject'),
      onSave: async d => { await api.post(`/whatsapp/messages/${m.id}/reject`, d); toast(t('common.saved'), 'ok'); closeModals(); draw(); } });
  }

  await draw();
}
