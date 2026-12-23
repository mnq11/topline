import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { statementModal } from '../statement.js';
import { h, btn, svg, money, poundsToPence, penceToPounds, badge, pill, table, toast, modal, fmtDate, customerLabel, debounce, empty, clear, spinner, menuBtn } from '../ui.js';
import { discLabel } from '../linecalc.js';

export default async function (view, params, ctx) {
  if (params.id) return detail(view, params.id, ctx);
  ctx.setTitle(t('nav.invoices'));
  const st = { status: params.query.get('status') || '', q: '' };
  const box = h('div', {}), chips = h('div', { class: 'chips' }), totals = h('div', { class: 'grid g3' });
  const opts = [['', t('common.all')], ['open', t('inv.openOnly')], ['overdue', t('invoice.overdue')], ['partially_paid', t('invoice.partially_paid')], ['paid', t('invoice.paid')]];

  async function load() {
    clear(chips).append(...opts.map(([v, l]) => h('button', { class: 'chip ' + (st.status === v ? 'on' : ''), onclick: () => { st.status = v; load(); } }, l)));
    clear(box).append(spinner());
    const rows = await api.get('/invoices?' + new URLSearchParams({ status: st.status, q: st.q }));
    clear(box); clear(totals);
    if (!rows.length) return box.append(h('div', { class: 'card' }, empty('🧾', t('invoice.none'))));
    const sum = k => rows.reduce((a, r) => a + r[k], 0);
    totals.append(
      h('div', { class: 'tile' }, h('div', { class: 'k' }, t('invoice.total')), h('div', { class: 'v num' }, money(sum('total_p')))),
      h('div', { class: 'tile ok' }, h('div', { class: 'k' }, t('invoice.paid_amount')), h('div', { class: 'v num' }, money(sum('paid_p')))),
      h('div', { class: 'tile warn' }, h('div', { class: 'k' }, t('invoice.balance')), h('div', { class: 'v num' }, money(sum('due_p')))));
    box.append(h('div', { class: 'card flush' }, table([
      { label: t('ord.code'), render: r => h('b', {}, r.code) }, { label: t('ord.customer'), render: r => customerLabel(r) },
      { label: t('invoice.issued_on'), render: r => fmtDate(r.issue_date) }, { label: t('invoice.due'), render: r => h('span', { class: r.status === 'overdue' ? 'countdown soon' : '' }, fmtDate(r.due_date)) },
      { label: t('invoice.total'), render: r => money(r.total_p), align: 'end' }, { label: t('invoice.paid_amount'), render: r => money(r.paid_p), align: 'end' },
      { label: t('invoice.balance'), render: r => r.due_p ? h('b', {}, money(r.due_p)) : '—', align: 'end' }, { label: t('common.status'), render: r => badge('invoice', r.status) },
    ], rows, { onRow: r => ctx.nav('invoices/' + r.id) })));
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } },
    h('input', { type: 'search', placeholder: t('invoice.searchPh'), oninput: debounce(e => { st.q = e.target.value; load(); }, 250) })),
    ctx.S.user.role === 'customer' ? btn(t('stmt.title'), { icon: 'invoices', onclick: () => statementModal(ctx.S.user.id) }) : null), chips, totals, box));
  await load();
}

async function detail(view, id, ctx) {
  const { S } = ctx, isAdmin = S.user.role === 'admin', canFin = ['admin', 'accountant'].includes(S.user.role), vatOn = S.settings.vat_registered === '1';
  const inv = await api.get('/invoices/' + id);
  ctx.setTitle(inv.code);

  function pay() {
    const amount = h('input', { value: penceToPounds(inv.due_p), inputmode: 'decimal', dir: 'ltr' });
    const method = h('select', {}, ['bank_transfer', 'cash', 'card', 'cheque', 'other'].map(m => h('option', { value: m }, t('pay.' + m))));
    const ref = h('input', {}), note = h('input', {});
    const key = crypto.randomUUID ? crypto.randomUUID() : String(Date.now());
    modal({
      title: t('invoice.recordPayment'), body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('invoice.balance'), ': ', h('b', {}, money(inv.due_p))),
        h('label', { class: 'f' }, t('invoice.amount') + ' (£)', amount), h('label', { class: 'f' }, t('invoice.method'), method),
        h('label', { class: 'f' }, t('invoice.reference'), ref), h('label', { class: 'f' }, t('ord.note'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const p = poundsToPence(amount.value);
        if (!(p > 0)) return toast(t('err.invalid_amount'), 'bad');
        try { await api.post(`/invoices/${inv.id}/payments`, { amount_p: p, method: method.value, reference: ref.value, note: note.value }, { 'Idempotency-Key': key }); toast(t('invoice.paymentSaved'), 'ok'); close(); ctx.refreshBadge(); ctx.reload(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function refund() {
    const open = (await api.get('/invoices?status=open')).filter(i => i.customer_account_id === inv.customer_account_id && i.id !== inv.id && i.total_p - i.credited_p - i.paid_p > 0 && !['draft', 'void'].includes(i.status));
    const left = i => i.total_p - i.credited_p - i.paid_p;
    const amount = h('input', { value: penceToPounds(inv.refund_due_p), inputmode: 'decimal', dir: 'ltr' }), ref = h('input', {});
    const refRow = h('label', { class: 'f' }, t('invoice.reference'), ref);
    const how = h('select', { onchange: () => {
      const to = open.find(i => 'inv:' + i.id === how.value);
      refRow.hidden = !!to; amount.value = penceToPounds(to ? Math.min(inv.refund_due_p, left(to)) : inv.refund_due_p);
    } }, ['bank_transfer', 'cash', 'card', 'cheque', 'other'].map(m => h('option', { value: m }, t('rf.by') + ' ' + t('pay.' + m))),
    open.map(i => h('option', { value: 'inv:' + i.id }, t('rf.toInvoice', { code: i.code, due: money(left(i)) }))));
    const key = crypto.randomUUID ? crypto.randomUUID() : String(Date.now());
    modal({
      title: t('rf.title'), body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('cn.refundDue'), ': ', h('b', {}, money(inv.refund_due_p))),
        h('label', { class: 'f' }, t('rf.how'), how), h('label', { class: 'f' }, t('invoice.amount') + ' (£)', amount), refRow),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const p = poundsToPence(amount.value), to = how.value.startsWith('inv:') ? +how.value.slice(4) : null;
        if (!(p > 0)) return toast(t('err.invalid_amount'), 'bad');
        try { await api.post(`/invoices/${inv.id}/refunds`, to ? { amount_p: p, to_invoice: to } : { amount_p: p, method: how.value, reference: ref.value }, { 'Idempotency-Key': key }); toast(t('rf.done'), 'ok'); close(); ctx.reload(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  const canCredit = canFin && !['draft', 'void'].includes(inv.status) && (inv.items.some(i => i.qty - i.credited_qty > 0) || inv.charges.some(c => !c.credited_net_p));

  function editInvoice() {
    const due = h('input', { type: 'date', dir: 'ltr', min: inv.issue_date, value: inv.due_date }), note = h('textarea', { rows: 3, maxLength: 1000 }, inv.note || '');
    modal({ title: t('invoice.edit') + ' — ' + inv.code, body: h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('invoice.editHelp')), h('label', { class: 'f' }, t('invoice.due'), due), h('label', { class: 'f' }, t('invoice.noteOn'), note)),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => { try { await api.patch('/invoices/' + inv.id, { due_date: due.value, note: note.value }); toast(t('common.saved'), 'ok'); close(); ctx.reload(); } catch (e) { toast(errMsg(e), 'bad'); } } })] });
  }

  function creditNote() {
    const reason = h('select', {}, ['returned', 'damaged', 'wrong_item', 'expired', 'other'].map(r => h('option', { value: r }, t('cn.reason_' + r))));
    const restock = h('input', { type: 'checkbox', checked: true }), note = h('input', {});
    reason.addEventListener('change', () => { restock.checked = reason.value === 'returned' || reason.value === 'wrong_item'; });
    const inputs = inv.items.map(i => {
      const left = i.qty - i.credited_qty;
      return { i, left, q: h('input', { type: 'number', min: 0, max: left, value: '', placeholder: '0', dir: 'ltr', disabled: left <= 0 }) };
    });
    const chg = inv.charges.map(c => ({ c, x: h('input', { type: 'checkbox', disabled: !!c.credited_net_p }) }));
    modal({
      title: t('cn.title') + ' — ' + inv.code, wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'notice' }, t('cn.help')),
        table([
          { label: t('invoice.desc'), render: r => h('span', { dir: 'ltr' }, r.i.description) },
          { label: t('cn.invoiced'), render: r => r.i.qty, align: 'end' },
          { label: t('cn.credited'), render: r => r.i.credited_qty || '—', align: 'end' },
          { label: t('ord.unitPrice'), render: r => money(r.i.unit_price_p), align: 'end' },
          { label: t('cn.qty'), render: r => r.q, align: 'end' },
        ], inputs),
        chg.map(r => h('label', { class: 'check' }, r.x, `${r.c.description} — ${money(r.c.net_p)}` + (r.c.credited_net_p ? ` (${t('cn.credited')})` : ''))),
        h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('cn.reason'), reason), h('label', { class: 'f' }, t('ord.note'), note)),
        h('label', { class: 'check' }, restock, t('cn.restock')), h('div', { class: 'muted small' }, t('cn.restockHelp'))),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('cn.issue'), { kind: 'primary', onclick: async () => {
        const items = inputs.filter(r => +r.q.value > 0).map(r => ({ invoice_item_id: r.i.id, qty: +r.q.value }));
        const charge_ids = chg.filter(r => r.x.checked).map(r => r.c.id);
        if (!items.length && !charge_ids.length) return toast(t('cn.pick'), 'bad');
        try { const r = await api.post(`/admin/invoices/${inv.id}/credit-notes`, { items, charge_ids, reason: reason.value, restock: restock.checked, note: note.value }); toast(t('cn.issued', { code: r.code }), 'ok'); close(); ctx.refreshBadge(); ctx.reload(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  const profitInvoice = async () => { try { const r = await api.post(`/profits/${canFin ? inv.distributor_id : 'me'}/invoices`, { invoice_ids: [inv.id] }); toast(t('pf.made', { code: r.code, sum: money(r.total_p) }), 'ok'); ctx.nav(canFin ? 'profits/' + inv.distributor_id : 'profits'); } catch (e) { toast(errMsg(e), 'bad'); } };
  const paper = [{ label: t('invoice.printCustomer'), icon: 'print', href: `/api/v1/invoices/${inv.id}/print` },
    inv.distributor_id && S.user.role !== 'customer' ? { label: t('invoice.printDistributor'), icon: 'print', href: `/api/v1/invoices/${inv.id}/print?copy=distributor` } : null,
    canFin ? { label: t('invoice.printInternal'), icon: 'print', href: `/api/v1/invoices/${inv.id}/print?copy=internal` } : null].filter(Boolean);
  // first what comes next for this invoice, then the papers, then everything rare in one list
  const actions = h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav('invoices') }),
    canFin && inv.due_p > 0 && inv.status !== 'void' ? btn(t('invoice.recordPayment'), { kind: 'primary', icon: 'plus', onclick: pay }) : null,
    canFin && inv.refund_due_p > 0 ? btn(t('rf.title'), { kind: 'primary', icon: 'receivables', onclick: refund }) : null,
    paper.length > 1 ? menuBtn(t('invoice.papers'), 'print', paper) : h('a', { class: 'btn', href: paper[0].href, target: '_blank' }, svg('print'), t('invoice.print')),
    menuBtn(t('common.moreActions'), 'menu', [
      inv.reservation_id ? { label: t('invoice.openOrder', { code: inv.reservation_code }), icon: 'orders', onclick: () => ctx.nav('orders/' + inv.reservation_id) } : null,
      S.user.role !== 'customer' && inv.distributor_id && inv.items.some(i => i.dist_profit_p) ? { label: t('pf.fromInvoice'), icon: 'profits', onclick: profitInvoice } : null,
      canFin && !['draft', 'void'].includes(inv.status) ? { label: t('invoice.edit'), icon: 'edit', onclick: editInvoice } : null,
      canCredit ? { label: t('cn.create'), icon: 'edit', onclick: creditNote } : null,
      S.dev && isAdmin && inv.due_p > 0 ? { label: t('dev.ageInvoice'), icon: 'backorders', onclick: async () => { await api.post('/dev/age-invoice', { id: inv.id, days: 30 }); await api.post('/dev/run-cron'); toast(t('dev.cronDone'), 'ok'); ctx.reload(); } } : null]));

  const delBox = h('div', {});
  api.get(`/invoices/${inv.id}/deliveries`).then(list => {
    if (!list.length && !['admin', 'warehouse'].includes(S.user.role)) return;
    delBox.append(h('div', { class: 'card stack' }, h('h3', {}, t('nav.deliveries')),
      ...list.map(d => h('div', { class: 'row between' }, h('span', {}, `${d.code} · ${fmtDate(d.scheduled_date)}${d.driver_name ? ' · ' + d.driver_name : ''}`), pill(t('dl.st_' + d.status), { planned: 'info', out: 'warn', delivered: 'ok', failed: 'bad' }[d.status] || ''))),
      !list.some(d => ['planned', 'out', 'delivered'].includes(d.status)) && ['admin', 'warehouse'].includes(S.user.role) && inv.status !== 'void' ? btn(t('dl.plan'), { icon: 'deliveries', onclick: () => ctx.nav('deliveries/ready') }) : null));
  }).catch(() => {});
  view.append(h('div', { class: 'stack' }, actions, delBox,
    h('div', { class: 'grid g2' },
      h('div', { class: 'card' }, h('div', { class: 'row between' }, h('h2', {}, inv.code), badge('invoice', inv.status)),
        h('dl', { class: 'kv' }, h('dt', {}, t('ord.customer')), h('dd', {}, customerLabel(inv)), h('dt', {}, t('invoice.issued_on')), h('dd', {}, fmtDate(inv.issue_date)), h('dt', {}, t('invoice.due')), h('dd', {}, fmtDate(inv.due_date)), inv.note ? [h('dt', {}, t('ord.note')), h('dd', {}, inv.note)] : null)),
      h('div', { class: 'card' }, h('div', { class: 'muted' }, t('invoice.balance')), h('div', { style: { fontSize: '34px', fontWeight: 800 }, class: 'num' }, money(inv.due_p)),
        h('div', { class: 'muted small' }, t('invoice.paidOf', { paid: money(inv.paid_p), total: money(inv.total_p) })),
        inv.distributor_id ? h('div', { class: 'muted small' }, t('invoice.distProfit') + ': ', h('b', { class: 'num' }, money(inv.items.reduce((a, i) => a + (i.dist_profit_p || 0), 0)))) : null,
        inv.credited_p ? h('div', { class: 'muted small' }, t('cn.creditedTotal'), ': −', money(inv.credited_p)) : null,
        inv.refund_due_p ? h('div', { class: 'notice warn', style: { marginTop: '8px' } }, t('cn.refundDue'), ': ', h('b', {}, money(inv.refund_due_p))) : null)),
    h('div', { class: 'card flush' }, table([
      { label: t('invoice.desc'), render: i => h('span', { dir: 'ltr' }, i.description) }, { label: t('ord.qty'), render: i => i.qty, align: 'end' },
      { label: t('ord.unitPrice'), render: i => money(i.unit_price_p), align: 'end' }, inv.discount_p ? { label: t('disc.label'), render: discLabel, align: 'end' } : null, vatOn ? { label: t('ord.vat'), render: i => i.vat_rate + '%', align: 'end' } : null,
      { label: t('ord.net'), render: i => money(i.line_net_p), align: 'end' },
      inv.credited_p ? { label: t('cn.credited'), render: i => i.credited_qty || '—', align: 'end' } : null,
    ].filter(Boolean), inv.items), h('div', { style: { padding: '14px 18px' } }, h('div', { class: 'sum num' },
      inv.charges.map(c => h('div', {}, h('span', {}, c.description), h('span', {}, money(c.net_p)))),
      h('div', {}, h('span', {}, t('ord.net')), h('span', {}, money(inv.subtotal_p))), vatOn ? h('div', {}, h('span', {}, t('ord.vat')), h('span', {}, money(inv.vat_p))) : null,
      h('div', { class: 'grand' }, h('span', {}, t('ord.total')), h('span', {}, money(inv.total_p)))))),
    inv.credit_notes.length ? h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 0' } }, h('h2', {}, t('cn.list'))),
      table([
        { label: t('ord.code'), render: n => h('b', {}, n.code) }, { label: t('ord.created'), render: n => fmtDate(n.issue_date) },
        { label: t('cn.reason'), render: n => t('cn.reason_' + n.reason) }, { label: t('ord.note'), render: n => n.note || '—' },
        { label: t('cn.total'), render: n => h('b', {}, '−' + money(n.total_p)), align: 'end' },
        { label: '', render: n => h('a', { class: 'btn sm', href: `/api/v1/credit-notes/${n.id}/print`, target: '_blank' }, svg('print'), t('cn.print')) },
      ], inv.credit_notes)) : null,
    h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 0' } }, h('h2', {}, t('invoice.payments'))),
      inv.payments.length ? table([
        { label: t('ord.created'), render: p => fmtDate(p.received_at) }, { label: t('invoice.method'), render: p => t('pay.' + p.method) },
        { label: t('invoice.reference'), render: p => p.reference || '—' }, { label: t('ord.by'), render: p => p.by_name },
        { label: t('invoice.amount'), render: p => h('b', {}, money(p.amount_p)), align: 'end' },
      ], inv.payments) : empty('💷', t('invoice.noPayments')))));
}
