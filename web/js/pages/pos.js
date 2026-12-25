// Cash and carry till: scan or search, take cash/card, print a receipt, and balance the drawer at the end of the shift.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, fmtDateTime, empty, clear, spinner, money, svg, prodCell } from '../ui.js';
import { formModal } from '../forms.js';
import { scanProducts } from '../scanner.js';

const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));
const sm = v => (v < 0 ? '−' : v > 0 ? '+' : '') + money(Math.abs(v || 0));
const pence = v => Math.round(parseFloat(String(v || '0').replace(',', '.')) * 100) || 0;

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.pos'));
  const st = { tab: params.parts[1] === 'shifts' ? 'shifts' : 'sell', cart: [], quote: null };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  async function draw() {
    clear(tabs).append(...['sell', 'shifts'].map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('pos.tab_' + k))));
    clear(body).append(spinner());
    try { await (st.tab === 'sell' ? sell : shifts)(); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  // ------------------------------------------------------------ selling
  async function sell() {
    const { shift } = await api.get('/pos/shift');
    if (!shift) {
      clear(body).append(h('div', { class: 'card stack', style: { maxWidth: '460px' } }, h('h3', { style: { margin: 0 } }, t('pos.noShift')), h('div', { class: 'muted' }, t('pos.noShiftHint')),
        btn(t('pos.openShift'), { kind: 'primary', onclick: () => formModal({ title: t('pos.openShift'), fields: [{ key: 'opening_float_p', label: t('pos.float'), type: 'money', value: 0, hint: t('pos.floatHint'), span: true }],
          onSave: async d => { await api.post('/pos/shift/open', { opening_float_p: d.opening_float_p || 0 }); toast(t('common.saved'), 'ok'); draw(); } }) })));
      return;
    }
    const scan = h('input', { placeholder: t('pos.scanHint'), dir: 'ltr', autocomplete: 'off', style: { fontSize: '1.05rem' } });
    const results = h('div', { class: 'stack' }), cartBox = h('div', {}), totals = h('div', { class: 'stack' });
    const shiftBar = h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
      h('div', { class: 'chips' }, pill(`${shift.code} · ${fmtDateTime(shift.opened_at)}`), pill(`${t('pos.sales')}: ${shift.sales}`), pill(`${t('pos.takings')}: ${money(shift.total_p)}`, 'ok')),
      btn(t('pos.closeShift'), { onclick: closeShift }));
    clear(body).append(h('div', { class: 'stack' }, shiftBar,
      h('div', { class: 'grid g2', style: { alignItems: 'start' } },
        h('div', { class: 'stack' }, h('label', { class: 'f' }, t('pos.scan'), scan), h('div', {}, btn(t('scan.open'), { icon: 'scan', onclick: camera })), results),
        h('div', { class: 'card stack' }, h('h3', { style: { margin: 0 } }, t('pos.basket')), cartBox, totals))));
    scan.focus();

    const add = (p, n = 1) => {
      if (!p.active) return toast(t('err.product_unavailable'), 'bad');
      const line = st.cart.find(l => l.p.id === p.id);
      const want = (line ? line.qty : 0) + n;
      if (want > p.available) { toast(t('pos.onlyN', { n: p.available, name: p.name }), 'warn'); return; }
      if (line) line.qty = want; else st.cart.push({ p, qty: n });
      refresh();
    };
    const camera = () => scanProducts(ctx, { onProduct: async sp => {
      const p = await api.get('/pos/lookup?code=' + encodeURIComponent(sp.sku)), had = st.cart.find(l => l.p.id === p.id), before = had ? had.qty : 0;
      add(p, 1); const now = st.cart.find(l => l.p.id === p.id); return now && now.qty > before ? t('scan.inCart', { n: now.qty }) : null;
    } });
    async function refresh() {
      if (!st.cart.length) { st.quote = null; renderCart(); return; }
      try { st.quote = await api.post('/pos/quote', { items: st.cart.map(l => ({ product_id: l.p.id, qty: l.qty })) }); } catch (e) { toast(errMsg(e), 'bad'); }
      renderCart();
    }
    function renderCart() {
      const q = st.quote;
      clear(cartBox).append(st.cart.length ? table([
        { label: t('inv.product'), render: l => prodCell(l.p.sku, l.p.name, l.p.sku, { size: 'lg' }) },
        { label: t('ord.qty'), render: l => h('div', { class: 'row', style: { gap: '4px', justifyContent: 'flex-end', flexWrap: 'nowrap' } },
          h('button', { class: 'iconbtn', type: 'button', onclick: () => { l.qty -= 1; if (l.qty < 1) st.cart.splice(st.cart.indexOf(l), 1); refresh(); } }, '−'),
          h('b', { class: 'num', style: { minWidth: '28px', textAlign: 'center' } }, l.qty),
          h('button', { class: 'iconbtn', type: 'button', onclick: () => add(l.p, 1) }, '+')), align: 'end' },
        { label: t('ord.total'), render: l => { const x = q && q.lines.find(y => y.product_id === l.p.id); return x ? money(x.line_net_p + x.line_vat_p) : ''; }, align: 'end', cls: 'num' },
        { label: '', render: l => h('button', { class: 'iconbtn', type: 'button', onclick: () => { st.cart.splice(st.cart.indexOf(l), 1); refresh(); } }, '×') }], st.cart) : empty('🛒', t('pos.empty')));
      clear(totals).append(q ? h('div', { class: 'stack' },
        h('div', { class: 'row between muted' }, h('span', {}, t('pos.subtotal')), h('span', { class: 'num' }, money(q.subtotal_p))),
        h('div', { class: 'row between muted' }, h('span', {}, 'VAT'), h('span', { class: 'num' }, money(q.vat_p))),
        h('div', { class: 'row between' }, h('b', { style: { fontSize: '1.3rem' } }, t('ord.total')), h('b', { class: 'num', style: { fontSize: '1.6rem' } }, money(q.total_p))),
        h('div', { class: 'row' }, btn(t('pos.pay'), { kind: 'primary', style: { flex: 1, fontSize: '1.1rem' }, onclick: payForm }), btn(t('pos.clear'), { onclick: () => { st.cart = []; refresh(); } }))) : null);
    }
    async function lookup(code) {
      try { add((await api.get('/pos/lookup?code=' + encodeURIComponent(code))), 1); scan.value = ''; clear(results); } catch (e) {
        if (e.code === 'code_unknown') { try { const r = (await api.get('/pos/search?q=' + encodeURIComponent(code))).items; showResults(r); if (!r.length) toast(errMsg(e), 'bad'); } catch (e2) { toast(errMsg(e2), 'bad'); } } else toast(errMsg(e), 'bad');
      }
    }
    function showResults(list) {
      clear(results).append(list.length ? h('div', { class: 'card flush' }, table([
        { label: t('inv.product'), render: p => prodCell(p.sku, p.name, p.sku, { size: 'lg' }) },
        { label: t('pos.price'), render: p => money(p.price_p), align: 'end', cls: 'num' }, { label: t('wo.available'), render: p => p.available, align: 'end', cls: 'num' },
        { label: '', render: p => btn(t('pos.add'), { small: true, kind: 'primary', disabled: !p.available, onclick: () => { add(p, 1); } }) }], list)) : null);
    }
    scan.addEventListener('keydown', e => { if (e.key === 'Enter' && scan.value.trim()) { e.preventDefault(); lookup(scan.value.trim()); } });
    let timer; scan.addEventListener('input', () => { clearTimeout(timer); const v = scan.value.trim(); if (v.length < 2) { clear(results); return; } timer = setTimeout(async () => { try { showResults((await api.get('/pos/search?q=' + encodeURIComponent(v))).items); } catch (e) { /* ignore while typing */ } }, 250); });
    renderCart();
    if (st.cart.length) refresh();

    // payment
    function payForm() {
      const q = st.quote, total = q.total_p;
      const cash = h('input', { type: 'number', step: '0.01', min: 0, dir: 'ltr', placeholder: '0.00' }), card = h('input', { type: 'number', step: '0.01', min: 0, dir: 'ltr', placeholder: '0.00' });
      const info = h('div', { class: 'row between' }), done = btn(t('pos.complete'), { kind: 'primary', disabled: true });
      const calc = () => {
        const c = pence(cash.value), k = pence(card.value), due = total - k;
        const change = c - Math.max(due, 0), short = total - c - k;
        info.replaceChildren(short > 0 ? h('b', { style: { color: 'var(--bad)' } }, `${t('pos.short')}: ${money(short)}`) : h('b', { style: { color: 'var(--ok)', fontSize: '1.2rem' } }, `${t('pos.change')}: ${money(Math.max(change, 0))}`),
          ...(k > total ? [h('span', { class: 'muted' }, t('err.overpayment'))] : []));
        done.disabled = short > 0 || k > total || (c + k) <= 0;
      };
      const quick = v => h('button', { class: 'chip', type: 'button', onclick: () => { cash.value = (v / 100).toFixed(2); calc(); } }, money(v));
      cash.addEventListener('input', calc); card.addEventListener('input', calc);
      modal({ title: t('pos.pay'), body: h('div', { class: 'stack' },
        h('div', { class: 'row between' }, h('b', { style: { fontSize: '1.2rem' } }, t('ord.total')), h('b', { class: 'num', style: { fontSize: '1.8rem' } }, money(total))),
        h('div', { class: 'chips' }, quick(total), [500, 1000, 2000, 5000].filter(v => v > total).slice(0, 3).map(quick)),
        h('div', { class: 'grid g2' }, h('label', { class: 'f' }, t('pos.cashGiven'), cash), h('label', { class: 'f' }, t('pos.cardAmount'), card,
          h('button', { class: 'chip', type: 'button', onclick: () => { card.value = (total / 100).toFixed(2); cash.value = ''; calc(); } }, t('pos.cardFull')))), info),
      footer: close => [btn(t('common.cancel'), { onclick: close }), Object.assign(done, { onclick: async () => {
        done.disabled = true;
        try {
          const pays = []; if (pence(cash.value)) pays.push({ method: 'cash', amount_p: pence(cash.value) }); if (pence(card.value)) pays.push({ method: 'card', amount_p: pence(card.value) });
          const s = await api.post('/pos/sales', { items: st.cart.map(l => ({ product_id: l.p.id, qty: l.qty })), payments: pays });
          close(); st.cart = []; st.quote = null; receipt(s); draw();
        } catch (e) { toast(errMsg(e), 'bad'); done.disabled = false; }
      } })] });
      cash.focus(); calc();
    }
  }

  function receiptHtml(s) {
    const esc = x => String(x ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    return `<!doctype html><meta charset="utf-8"><title>${esc(s.code)}</title><style>body{font:13px/1.35 monospace;width:72mm;margin:0 auto;padding:6px}h1{font-size:15px;text-align:center;margin:0}
      .c{text-align:center}table{width:100%;border-collapse:collapse}td{padding:1px 0;vertical-align:top}td.r{text-align:right;white-space:nowrap}hr{border:0;border-top:1px dashed #000}</style>
      <div class="c"><img src="${location.origin}/media/brand/logo.png" alt="Topline" style="width:52mm;height:auto"></div><h1>${esc(ctx.S.settings.company_name || 'Topline Wholesale Group Ltd')}</h1><div class="c">Birmingham, UK</div><hr>
      <div>${esc(s.code)} · ${esc(s.invoice_code)}<br>${esc(fmtDateTime(s.created_at))}<br>${esc(t('pos.cashier'))}: ${esc(s.cashier_name)}</div><hr>
      <table>${s.items.map(i => `<tr><td>${esc(i.qty)} × ${esc(i.description)}</td><td class="r">${esc(money(i.line_net_p + i.line_vat_p))}</td></tr>`).join('')}</table><hr>
      <table><tr><td>${esc(t('pos.subtotal'))}</td><td class="r">${esc(money(s.subtotal_p))}</td></tr><tr><td>VAT</td><td class="r">${esc(money(s.vat_p))}</td></tr>
      <tr><td><b>${esc(t('ord.total'))}</b></td><td class="r"><b>${esc(money(s.total_p))}</b></td></tr>
      ${s.tendered_p ? `<tr><td>${esc(t('pos.cashGiven'))}</td><td class="r">${esc(money(s.tendered_p))}</td></tr><tr><td>${esc(t('pos.change'))}</td><td class="r">${esc(money(s.change_p))}</td></tr>` : ''}
      ${s.card_p ? `<tr><td>${esc(t('pos.cardAmount'))}</td><td class="r">${esc(money(s.card_p))}</td></tr>` : ''}</table><hr><div class="c">${esc(t('pos.thanks'))}</div>`;
  }
  function receipt(s) {
    modal({ title: `${s.code} ✓`, body: h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('b', { style: { fontSize: '1.6rem' } }, money(s.total_p)), s.change_p ? pill(`${t('pos.change')}: ${money(s.change_p)}`, 'warn') : pill(t('pos.paid'), 'ok')),
      table([{ label: t('inv.product'), render: i => i.sku ? prodCell(i.sku, i.description, null, { size: 'sm', bold: false }) : i.description }, { label: t('ord.qty'), render: i => i.qty, align: 'end', cls: 'num' }, { label: t('ord.total'), render: i => money(i.line_net_p + i.line_vat_p), align: 'end', cls: 'num' }], s.items)),
    footer: close => [btn(t('pos.printReceipt'), { onclick: () => { const w = window.open('', '_blank', 'width=380,height=640'); if (!w) return toast(t('pos.popup'), 'warn'); w.document.open(); w.document.write(receiptHtml(s)); w.document.close(); w.focus(); setTimeout(() => w.print(), 250); } }),
      btn(t('pos.newSale'), { kind: 'primary', onclick: close })] });
  }

  function closeShift() {
    api.get('/pos/shift').then(({ shift }) => formModal({ title: t('pos.closeShift'), intro: t('pos.closeHint'), fields: [
      { key: 'counted_cash_p', label: t('pos.counted'), type: 'money', required: true, span: true, hint: `${t('pos.expected')}: ${money(shift.expected_cash_now_p)} (${t('pos.float')} ${money(shift.opening_float_p)} + ${t('pos.cashSales')} ${money(shift.cash_p)})` },
      { key: 'note', label: t('ord.note'), span: true }],
    onSave: async d => { if (d.counted_cash_p == null) throw new Error(t('err.invalid_amount')); const s = await api.post('/pos/shift/close', d); st.cart = []; toast(s.variance_p ? t('pos.varianceN', { v: sm(s.variance_p) }) : t('pos.balanced'), s.variance_p ? 'warn' : 'ok'); draw(); } }));
  }

  // ------------------------------------------------------------ shifts
  async function shifts() {
    const list = (await api.get('/pos/shifts')).items;
    clear(body).append(list.length ? h('div', { class: 'card flush' }, table([
      { label: t('ord.code'), render: s => h('b', {}, s.code) }, { label: t('pos.cashier'), render: s => s.cashier_name }, { label: t('pos.opened'), render: s => fmtDateTime(s.opened_at) },
      { label: t('pos.sales'), render: s => s.sales, align: 'end', cls: 'num' }, { label: t('pos.takings'), render: s => money(s.total_p), align: 'end', cls: 'num' },
      { label: t('pos.variance'), render: s => s.status === 'open' ? pill(t('pos.open'), 'warn') : h('span', { class: s.variance_p ? 'bad' : '' }, sm(s.variance_p)), align: 'end', cls: 'num' }], list, { onRow: showShift })) : empty('🧾', t('pos.noShifts')));
  }
  async function showShift(row) {
    const s = await api.get('/pos/shifts/' + row.id);
    modal({ title: `${s.code} · ${s.cashier_name}`, wide: true, body: h('div', { class: 'stack' },
      h('div', { class: 'grid g3' }, tile(t('pos.takings'), money(s.total_p)), tile(t('pos.cashSales'), money(s.cash_p)), tile(t('pos.cardSales'), money(s.card_p)),
        tile(t('pos.float'), money(s.opening_float_p)), tile(t('pos.expected'), money(s.status === 'closed' ? s.expected_cash_p : s.expected_cash_now_p)),
        s.status === 'closed' ? tile(t('pos.variance'), sm(s.variance_p), s.variance_p ? 'bad' : 'ok') : tile(t('common.status'), t('pos.open'), 'warn')),
      s.sales_list.length ? table([{ label: t('ord.code'), render: x => x.code }, { label: t('stmt.t_invoice'), render: x => x.invoice_code }, { label: t('common.date'), render: x => fmtDateTime(x.created_at) },
        { label: t('ord.total'), render: x => money(x.total_p), align: 'end', cls: 'num' }, { label: '', render: x => btn(t('pos.receipt'), { small: true, onclick: async () => { receipt(await api.get('/pos/sales/' + x.id)); } }) }], s.sales_list) : empty('🧾', t('pos.noSales')),
      s.note ? h('div', { class: 'muted' }, s.note) : null) });
  }

  draw();
}
