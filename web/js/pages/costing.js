// Costing: containers with landed cost (list, editor) and the margins report.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, modal, money, poundsToPence, penceToPounds, num, pill, table, toast, confirmBox, fmtDate, empty, clear, spinner, prodCell, withPreview } from '../ui.js';

const KINDS = ['clearance', 'duty', 'loading', 'port', 'transport', 'storage', 'insurance', 'other'];      // freight has its own section
const FIELDS = ['p', 'q', 'u', 's', 'd', 'b', 'x'];         // the inputs of a product line
const FLAG_TONE = { ok: 'ok', low: 'warn', below_cost: 'bad', no_cost: '' };

export default async function (view, params, ctx) {
  if (params.id) return editor(view, params.id, ctx);
  ctx.setTitle(t('nav.costing'));
  const st = { tab: params.query.get('tab') === 'margins' ? 'margins' : 'containers', days: 30, issues: false };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});

  function drawTabs() {
    clear(tabs).append(...['containers', 'margins'].map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('co.tab_' + k))));
  }
  async function draw() {
    drawTabs(); clear(body).append(spinner());
    try { await (st.tab === 'containers' ? containersTab() : marginsTab()); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }

  async function containersTab() {
    const rows = await api.get('/admin/containers');
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'notice' }, t('co.help')),
      h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('co.code'), render: r => h('b', {}, r.code) },
        { label: t('co.supplier'), render: r => r.supplier || '—' },
        { label: t('co.reference'), render: r => h('span', { dir: 'ltr' }, r.reference || '—') },
        { label: t('co.arrival'), render: r => fmtDate(r.arrival_date) },
        { label: t('co.units'), render: r => r.units, align: 'end' },
        { label: t('co.goods'), render: r => money(r.goods_p), align: 'end' },
        { label: t('co.extra'), render: r => money(r.extra_p), align: 'end' },
        { label: t('co.landed'), render: r => h('b', {}, money(r.goods_p + r.extra_p)), align: 'end' },
        { label: t('co.status'), render: r => pill(t(r.incomplete ? 'co.incomplete' : 'co.' + r.status), r.status === 'received' ? 'ok' : 'warn') },
      ], rows, { onRow: r => ctx.nav('costing/' + r.id) }) : empty('🚢', t('co.none')))));
  }

  async function marginsTab() {
    const r = await api.get('/admin/costing?days=' + st.days);
    const s = r.summary;
    const tile = (k, v, tone = '', sub) => h('div', { class: 'tile ' + tone }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v), sub ? h('div', { class: 's' }, sub) : null);
    const rows = r.products.filter(p => !st.issues || p.flag !== 'ok');
    const pct = v => v == null ? '—' : v + '%';
    const periods = h('div', { class: 'chips' }, [7, 30, 90, 365].map(d => h('button', { class: 'chip ' + (st.days === d ? 'on' : ''), onclick: () => { st.days = d; draw(); } }, t('co.period', { n: d }))));
    clear(body).append(h('div', { class: 'stack' }, periods,
      h('div', { class: 'grid g4' },
        tile(t('co.revenue'), money(s.revenue_p), '', s.credits_p ? t('co.credits') + ': −' + money(s.credits_p) : ''),
        tile(t('co.cogs'), money(s.cogs_p)),
        tile(t('co.profit'), money(s.gross_profit_p), s.gross_profit_p < 0 ? 'bad' : 'ok'),
        tile(t('co.margin'), pct(s.gross_margin_pct))),
      s.uncosted_lines ? h('div', { class: 'notice warn' }, t('co.uncosted', { n: s.uncosted_lines })) : null,
      h('div', { class: 'row between' }, h('div', { class: 'muted small' }, t('co.threshold', { n: r.min_margin_pct })),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: st.issues, onchange: e => { st.issues = e.target.checked; draw(); } }), t('co.onlyIssues'))),
      h('div', { class: 'card flush' }, rows.length ? table([
        { label: t('inv.sku'), render: p => h('span', { dir: 'ltr' }, p.sku) },
        { label: t('inv.product'), render: p => prodCell(p.sku, p.name, null, { size: 'sm', bold: false }) },
        { label: t('co.cost'), render: p => p.cost_p == null ? '—' : money(p.cost_p), align: 'end' },
        { label: t('co.price'), render: p => money(p.base_price_p), align: 'end' },
        { label: t('co.markup'), render: p => p.cost_p ? pct(Math.round((p.base_price_p - p.cost_p) * 1000 / p.cost_p) / 10) : '—', align: 'end' },
        { label: t('co.mCustomer'), render: p => pct(p.margin_pct), align: 'end' },
        { label: t('co.dprice'), render: p => p.dist_price_p == null ? '—' : money(p.dist_price_p), align: 'end' },
        { label: t('co.mDist'), render: p => pct(p.dist_margin_pct), align: 'end' },
        { label: t('common.status'), render: p => pill(t('co.flag_' + p.flag), FLAG_TONE[p.flag]) },
      ], rows) : empty('✓', t('co.noMargins')))));
  }

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'row between' }, h('div', {}), btn(t('co.new'), { kind: 'primary', icon: 'plus', onclick: () => ctx.nav('costing/new') })), tabs, body));
  await draw();
}

// thousandths of a currency unit <-> text (three decimals are enough for every currency, including dinars and rials)
const toM = v => Math.round(num(v) * 1000);
const fromM = m => { const x = (m / 1000).toFixed(3); return x.endsWith('0') ? x.slice(0, -1) : x; };
const inCur = (m, cur) => cur === 'GBP' ? money(Math.round(m / 10)) : (m / 1000).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 3 }) + ' ' + cur;
const CUR = ['GBP', 'USD', 'EUR', 'CNY', 'AED', 'SAR', 'YER', 'TRY', 'INR', 'EGP', 'OMR', 'JOD', 'MYR', 'THB', 'VND', 'IDR', 'PKR', 'ETB'];

async function editor(view, id, ctx) {
  const isNew = id === 'new';
  // what is being typed is also kept in this browser until it is saved, so leaving the page or a lost connection costs nothing
  const box = k => `topline.container.${ctx.S.user.id}.${k}`;
  const local = { get: k => { try { return JSON.parse(localStorage.getItem(box(k))); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem(box(k), JSON.stringify(v)); } catch (e) { /* private mode */ } }, del: k => { try { localStorage.removeItem(box(k)); } catch (e) { /* private mode */ } } };
  let stock, c;
  try { [stock, c] = await Promise.all([api.get('/admin/products'), isNew ? Promise.resolve(null) : api.get('/admin/containers/' + id)]); }
  catch (e) {
    const mine = e.code === 'container_not_found' && (local.get(id) || local.get('saved.' + id));
    if (!mine) throw e;
    local.set('new', mine); local.del(id); local.del('saved.' + id); return ctx.nav('costing/new');      // the server no longer has it: carry on from this browser's copy
  }
  const kept = c && c.status === 'received' ? null : local.get(id);
  const form0 = isNew ? kept : c.form;                    // an unfinished form to put back
  const locked = !!c && c.status === 'received';
  ctx.setTitle(isNew ? t('co.new') : c.code);

  const products = stock.filter(s => s.active && !s.root_id);          // a container brings the main unit; pieces are opened from it
  const label = s => `${s.sku} — ${s.name}`;
  const byLabel = new Map(products.map(s => [label(s), s]));
  const byId = new Map(stock.map(s => [s.id, s]));
  stock.forEach(s => { if (!byLabel.has(label(s))) byLabel.set(label(s), s); });
  // a code, a barcode or part of a name is enough when only one product fits
  const low = v => String(v || '').trim().toLowerCase();
  function find(text) {
    const q = low(text); if (!q) return [];
    if (byLabel.has(text)) return [byLabel.get(text)];
    const exact = products.filter(s => [s.sku, s.barcode, s.carton_barcode, s.name, s.name_ar].some(x => low(x) === q));
    return exact.length ? exact : products.filter(s => q.split(/\s+/).every(w => low(s.sku + ' ' + s.name + ' ' + (s.name_ar || '')).includes(w)));
  }

  const supplier = h('input', { value: (form0 || c)?.supplier || '', disabled: locked });
  const reference = h('input', { value: (form0 || c)?.reference || '', dir: 'ltr', disabled: locked });
  const arrival = h('input', { type: 'date', value: (form0 || c)?.arrival_date || '', dir: 'ltr', disabled: locked });
  const basis = h('select', { disabled: locked }, h('option', { value: 'value' }, t('co.byValue')), h('option', { value: 'qty' }, t('co.byQty')));
  basis.value = (form0 || c)?.alloc_basis || 'value';
  const note = h('input', { value: (form0 || c)?.note || '', disabled: locked });

  const curSel = v => { const e = h('select', { dir: 'ltr', disabled: locked }, CUR.map(c => h('option', { value: c }, c))); e.value = v; return e; };
  const goodsCur = curSel((form0 || c)?.goods_currency || 'GBP');
  goodsCur.addEventListener('change', () => { lines.forEach(e => { e.uLabel.textContent = unitLabel(); }); needRates(); });
  const unitLabel = () => t('co.unitCostCur', { cur: goodsCur.value });
  const fxState = Object.fromEntries(Object.entries(Object.assign({}, c?.fx, form0?.fx)).map(([k, v]) => [k, Object.assign({}, v)]));      // currency -> {rate, source, rate_date}
  const fxBox = h('div', { class: 'stack' }), fxCard = h('div', { class: 'card stack', hidden: true }, h('div', { class: 'row between' }, h('h2', {}, t('co.rates')),
    locked ? null : btn(t('co.liveRates'), { small: true, icon: 'refresh', onclick: () => needRates(true) })), h('div', { class: 'muted small' }, t('co.ratesHelp')), fxBox,
    h('div', { class: 'tiny' }, h('a', { href: 'https://www.exchangerate-api.com', target: '_blank', rel: 'noopener' }, 'Rates By Exchange Rate API')));
  const used = () => [...new Set([goodsCur.value, ...costs.filter(e => e.a.value !== '').map(e => e.cur.value)])].filter(x => x !== 'GBP');

  // draw one rate row per foreign currency in use; missing ones (or all, when asked) are filled with today's market rate
  let fxSeq = 0;
  async function needRates(force) {
    const list = used(), my = ++fxSeq;
    fxCard.hidden = !list.length;
    if (!locked && list.some(k => force || !fxState[k]?.rate)) {
      try {
        const r = await api.get('/fx/rates');
        if (my !== fxSeq) return;
        for (const k of list) if (r.rates[k] && (force || !fxState[k]?.rate)) fxState[k] = { rate: r.rates[k], source: 'live', rate_date: r.rate_date };
        if (force) toast(r.stale ? t('co.ratesStale', { date: fmtDate(r.rate_date) }) : t('co.ratesOk', { date: fmtDate(r.rate_date) }), r.stale ? 'bad' : 'ok');
      } catch (e) { if (force || !fxWarned) toast(errMsg(e), 'bad'); fxWarned = true; }
    }
    clear(fxBox).append(...list.map(k => {
      const x = fxState[k] || (fxState[k] = { rate: '', source: 'manual', rate_date: null });
      const tag = h('span', { class: 'muted small' });
      const say = () => { const v = num(x.rate); tag.textContent = [x.source === 'live' ? t('co.rateLive', { date: fmtDate(x.rate_date) }) : t('co.rateManual'), v > 0 ? `£1 = ${(1 / v).toLocaleString('en-GB', { maximumFractionDigits: 4 })} ${k}` : ''].filter(Boolean).join(' · '); };
      const inp = h('input', { inputmode: 'decimal', dir: 'ltr', value: x.rate, disabled: locked, 'data-cur': k, 'aria-label': t('ex.rate', { cur: k }), oninput: ev => { const v = num(ev.target.value); x.rate = Number.isNaN(v) ? '' : String(v); x.source = 'manual'; x.rate_date = null; say(); }, onchange: calc });
      say();
      return h('div', { class: 'row' }, h('b', { dir: 'ltr' }, '1 ' + k + ' = £'), h('div', { style: { width: '150px' } }, inp), tag);
    }));
    calc();
  }
  let fxWarned = false;

  const lineBox = h('div', { class: 'stack' }), costBox = h('div', { class: 'stack' }), shipBox = h('div', { class: 'stack' });
  const lines = [], costs = [];
  const totals = h('div', { class: 'sum num' });

  const del = (arr, e, getRow) => h('button', { class: 'iconbtn', type: 'button', disabled: locked, 'aria-label': t('common.delete'), onclick: () => { getRow().remove(); arr.splice(arr.indexOf(e), 1); calc(); } }, svg('trash'));

  // `it` is a saved line, `raw` one put back exactly as it was typed
  function addLine(it, raw) {
    const s = it ? byId.get(it.product_id) : null;
    const e = {
      p: h('input', { list: 'cplist', placeholder: t('co.pickProduct'), dir: 'ltr', value: s ? label(s) : '', disabled: locked }),
      q: h('input', { inputmode: 'numeric', dir: 'ltr', value: it ? it.qty : '', disabled: locked }),
      u: h('input', { inputmode: 'decimal', dir: 'ltr', value: it ? fromM(it.unit_cost_orig_m) : '', disabled: locked }), uLabel: h('span', {}, unitLabel()),
      s: h('input', { inputmode: 'decimal', dir: 'ltr', value: it ? penceToPounds(it.sell_price_p) : '', disabled: locked }),
      d: h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: '0', value: it?.sell_disc_bp ? String(it.sell_disc_bp / 100) : '', disabled: locked }),
      b: h('input', { dir: 'ltr', value: it?.batch_no || '', disabled: locked }),
      x: h('input', { type: 'date', dir: 'ltr', value: it?.expiry_date || '', disabled: locked }),
      out: h('div', { class: 'muted small row', style: { gap: '4px 18px' } }),
    };
    const row = h('div', { class: 'card stack', style: { padding: '12px', gap: '8px' } },
      h('div', { class: 'row between' }, h('label', { class: 'f grow' }, t('inv.product'), withPreview(e.p)), del(lines, e, () => row)),
      h('div', { class: 'grid g5 g6' }, h('label', { class: 'f' }, t('ord.qty'), e.q), h('label', { class: 'f' }, e.uLabel, e.u), h('label', { class: 'f' }, t('co.sell'), e.s), h('label', { class: 'f' }, t('co.sellDisc'), e.d),
        h('label', { class: 'f' }, t('co.batch'), e.b), h('label', { class: 'f' }, t('co.expiry'), e.x)), e.out);
    if (raw) { for (const k of FIELDS) e[k].value = raw[k] || ''; e.p.dispatchEvent(new Event('input')); }
    e.p.addEventListener('change', () => { const fit = find(e.p.value); if (fit.length === 1 && e.p.value !== label(fit[0])) { e.p.value = label(fit[0]); e.p.dispatchEvent(new Event('input')); } const x = byLabel.get(e.p.value); if (x && !e.s.value && x.base_price_p) e.s.value = penceToPounds(x.base_price_p); });
    for (const el of [e.p, e.q, e.u, e.s, e.d]) el.addEventListener('change', calc);
    e.setPrice = p => { e.s.value = penceToPounds(p); calc(); };
    lines.push(e); lineBox.append(row);
  }

  function addCost(cs, ship = cs?.kind === 'freight', raw) {
    const e = {
      k: ship ? { value: 'freight' } : h('select', { disabled: locked }, KINDS.map(k => h('option', { value: k }, t('co.kind_' + k)))),
      a: h('input', { inputmode: 'decimal', dir: 'ltr', value: cs ? fromM(cs.amount_orig_m) : '', disabled: locked }),
      cur: curSel(cs?.currency || goodsCur.value), gbp: h('div', { class: 'num small muted gbp' }, cs ? money(cs.amount_p) : ''),
      n: h('input', { value: cs?.note || '', disabled: locked }),
    };
    if (cs && !ship) e.k.value = cs.kind;
    if (raw) { if (!ship) e.k.value = raw.kind || 'other'; e.a.value = raw.a || ''; e.cur.value = CUR.includes(raw.cur) ? raw.cur : 'GBP'; e.n.value = raw.n || ''; }
    const row = h('div', { class: 'costRow' + (ship ? ' ship' : '') },
      ship ? null : h('label', { class: 'f' }, t('common.type'), e.k), h('label', { class: 'f' }, t('co.amountCur'), e.a), h('label', { class: 'f' }, t('ex.currency'), e.cur), e.gbp, h('label', { class: 'f' }, t('co.note'), e.n), del(costs, e, () => row));
    e.a.addEventListener('change', () => needRates()); e.cur.addEventListener('change', () => needRates());
    costs.push(e); (ship ? shipBox : costBox).append(row);
  }

  // Read the form. Lines and costs that can be calculated go to items/costs; `todo` says what is missing in the others, and where.
  const rateOk = k => k === 'GBP' || parseFloat(fxState[k]?.rate) > 0;
  function read() {
    const todo = [], items = [], ready = [], cs = [], readyCosts = [];
    const need = (el, text) => { todo.push({ el, text }); };
    let n = 0;
    lines.forEach(e => {
      if (!e.p.value.trim() && !e.q.value && !e.u.value) return;
      n++;
      const at = t('co.lineNo', { n }) + ': ', before = todo.length, fit = byLabel.has(e.p.value) ? null : find(e.p.value), s = byLabel.get(e.p.value) || (fit.length === 1 ? fit[0] : null);
      const q = num(e.q.value), u = toM(e.u.value), sell = e.s.value.trim() === '' ? null : poundsToPence(e.s.value), disc = e.d.value.trim() === '' ? 0 : Math.round(num(e.d.value) * 100);
      if (!e.p.value.trim()) need(e.p, at + t('co.needProduct')); else if (!s) need(e.p, at + t(fit.length ? 'co.manyProducts' : 'co.noProduct', { q: e.p.value }));
      if (!e.q.value.trim()) need(e.q, at + t('co.needQty')); else if (!(q > 0 && Number.isInteger(q))) need(e.q, at + t('co.badQty'));
      if (!e.u.value.trim()) need(e.u, at + t('co.needCost')); else if (!(u >= 0)) need(e.u, at + t('co.badCost'));
      if (!(sell === null || sell >= 0)) need(e.s, at + t('co.badSell'));
      if (!(disc >= 0 && disc <= 10000)) need(e.d, at + t('co.badDisc'));
      if (todo.length === before && rateOk(goodsCur.value)) { ready.push(e); items.push({ product_id: s.id, qty: q, unit_cost_orig_m: u, sell_price_p: sell, sell_disc_bp: disc, batch_no: e.b.value.trim() || null, expiry_date: e.x.value || null }); }
    });
    if (!n) need(lines[0]?.p, t('co.needLine'));
    for (const e of costs) {
      if (e.a.value.trim() === '') continue;
      const a = toM(e.a.value);
      if (!(a >= 0)) { need(e.a, t('co.badAmount', { v: e.a.value })); continue; }
      if (rateOk(e.cur.value) && a) { readyCosts.push(e); cs.push({ kind: e.k.value, currency: e.cur.value, amount_orig_m: a, note: e.n.value.trim() || null }); }
    }
    used().filter(k => !rateOk(k)).forEach(k => need(fxBox.querySelector(`[data-cur="${k}"]`), t('err.fx_rate_required', { currency: k })));
    const head = { goods_currency: goodsCur.value, supplier: supplier.value.trim(), reference: reference.value.trim(), arrival_date: arrival.value || null, alloc_basis: basis.value, note: note.value.trim() };
    return { todo, ready, readyCosts, typed: n > 0 || costs.some(e => e.a.value.trim()) || !!(head.supplier || head.reference || head.note || head.arrival_date),
      data: Object.assign({ id: isNew ? null : +id, items, costs: cs, fx: Object.fromEntries(used().filter(rateOk).map(k => [k, fxState[k]])) }, head),
      form: Object.assign({ fx: Object.fromEntries(used().map(k => [k, fxState[k] || {}])), lines: lines.map(e => Object.fromEntries(FIELDS.map(k => [k, e[k].value]))).filter(x => x.p || x.q || x.u), costs: costs.filter(e => e.a.value.trim()).map(e => ({ kind: e.k.value, a: e.a.value, cur: e.cur.value, n: e.n.value })) }, head) };
  }
  const point = el => { if (el) { el.scrollIntoView({ block: 'center' }); el.focus({ preventScroll: true }); } };
  // everything has to be there for receiving and pricing; the first missing thing is shown and focused
  function complete() { const r = read(); if (!r.todo.length) return r.data; toast(r.todo[0].text, 'bad'); showTodo(r); point(r.todo[0].el); return null; }
  const draftOf = r => r.todo.length ? Object.assign(r.data, { form: r.form }) : r.data;
  // POST or PUT; a draft the server no longer has is saved again as a new one
  async function put(data) {
    let r;
    if (isNew) r = await api.post('/admin/containers', data);
    else try { r = await api.put('/admin/containers/' + id, data); } catch (e) { if (e.code !== 'container_not_found') throw e; r = await api.post('/admin/containers', Object.assign({}, data, { id: null })); }
    closed = true; local.del(id); local.set('saved.' + r.id, read().form); return r;
  }
  let closed = false, keepTimer = 0;
  const remember = () => { if (locked || closed) return; clearTimeout(keepTimer); keepTimer = setTimeout(() => { if (closed) return; const r = read(); if (r.typed) local.set(id, r.form); else local.del(id); }, 300); };
  const todoBox = h('div', { role: 'status' });
  function showTodo(r) {
    clear(todoBox); document.querySelectorAll('.costing .need').forEach(x => x.classList.remove('need'));
    if (!r.todo.length || !r.typed) return;
    r.todo.forEach(x => x.el && x.el.classList.add('need'));
    todoBox.append(h('div', { class: 'notice warn stack', style: { gap: '4px' } }, h('b', {}, t(r.ready.length ? 'co.todoPart' : 'co.todo')), r.todo.map(x => h('button', { type: 'button', class: 'linklike', onclick: () => point(x.el) }, '• ' + x.text))));
  }

  const pct = v => v == null ? '—' : v + '%';
  function paint(r, used_ = lines) {
    used_.forEach((e, i) => {
      const l = r.lines[i]; if (!l) return;
      const kv = (k, v, tone) => h('div', { class: 'cell ' + (tone || '') }, h('span', {}, k), h('b', { dir: 'ltr' }, v));
      clear(e.out).append(goodsCur.value !== 'GBP' ? kv(t('co.unitGbp'), money(l.unit_cost_p)) : null, kv(t('co.goods'), money(l.goods_p)), kv(t('co.shipShare'), `${money(l.ship_p)} (${money(l.ship_unit_p)} / ${t('co.unit')})`), kv(t('co.otherShare'), money(l.other_p)), l.uplift_pct != null ? kv(t('co.uplift'), `+${l.uplift_pct}%`) : null, kv(t('co.landed'), money(l.landed_total_p)),
        kv(t('co.landedUnit'), money(l.landed_unit_p), 'key'), (() => { const n = byLabel.get(e.p.value)?.units_per_carton || c?.items[i]?.units_per_carton; return n > 1 ? kv(t('co.perPiece'), money(l.landed_unit_p / n)) : null; })(), l.sell_disc_bp ? kv(t('co.sellNet'), money(l.sell_net_p)) : null, l.markup_pct != null ? kv(t('co.markup'), pct(l.markup_pct), l.markup_pct < 0 ? 'bad' : '') : null, l.margin_pct != null ? kv(t('co.margin'), pct(l.margin_pct), l.margin_pct < 0 ? 'bad' : '') : null, l.profit_unit_p != null ? kv(t('co.profitUnit'), money(l.profit_unit_p), l.profit_unit_p < 0 ? 'bad' : 'ok') : null,
        l.profit_p != null ? kv(t('co.netProfit'), money(l.profit_p), l.profit_p < 0 ? 'bad' : 'ok') : null, l.profit_p < 0 ? h('div', { class: 'cell bad' }, t('co.belowCost', { price: money(l.landed_unit_p) })) : null,
        locked ? null : btn(t('co.suggest'), { small: true, onclick: () => suggest(e, l) }));
    });
    const late = c?.late_p || 0, profit = r.profit_p - late;
    const line = (k, v, cls) => h('div', { class: cls || '' }, h('span', {}, k), h('span', {}, v));
    clear(totals).append(line(t('co.units'), r.units), line(t('co.goods'), money(r.goods_p)), line(t('co.shipTotal'), money(r.ship_p)), line(t('co.otherTotal'), money(r.other_p)), r.uplift_pct != null ? line(t('co.upliftTotal'), `+${r.uplift_pct}%`) : null, line(t('co.landed'), money(r.landed_p), 'grand'),
      line(t('co.revenueExp'), money(r.revenue_p)), late ? line(t('co.late'), '−' + money(late)) : null, line(t('co.netProfit'), h('b', { style: { color: profit < 0 ? 'var(--bad)' : 'var(--ok)' } }, `${money(profit)} · ${pct(r.revenue_p ? Math.round(profit * 1000 / r.revenue_p) / 10 : null)}`), 'grand'), r.landed_p ? line(t('co.markup'), pct(Math.round(profit * 1000 / (r.landed_p + late)) / 10)) : null);
  }

  // price from a wanted markup or margin, or matched to a competitor
  function suggest(e, l) {
    const mk = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: '25' }), mg = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: '20' }), out = h('b', { class: 'num', style: { fontSize: '20px' } }, '—'), info = h('div', { class: 'muted small' });
    const comp = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: '0.00' }); let price = null;
    const cost = l.landed_total_p / Math.max(1, num(e.q.value) || 1), k = 1 - (l.sell_disc_bp || 0) / 10000;
    const set = v => { price = v > 0 && Number.isFinite(v) ? Math.ceil(v / k / 5) * 5 : null; out.textContent = price ? money(price) : '—'; const net = price * k; info.textContent = price ? `${t('co.profitUnit')}: ${money(Math.round(net - cost))} · ${t('co.markup')}: ${pct(Math.round((net - cost) * 1000 / cost) / 10)} · ${t('co.margin')}: ${pct(Math.round((net - cost) * 1000 / net) / 10)}` : ''; };
    mk.addEventListener('input', () => { mg.value = comp.value = ''; set(cost * (1 + num(mk.value) / 100)); });
    mg.addEventListener('input', () => { mk.value = comp.value = ''; const m = num(mg.value); set(m < 100 ? cost / (1 - m / 100) : 0); });
    comp.addEventListener('input', () => { mk.value = mg.value = ''; set(poundsToPence(comp.value) * k); });
    modal({ title: t('co.suggest') + ' — ' + e.p.value, body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('co.landedUnit') + ': ' + money(l.landed_unit_p)),
      h('div', { class: 'grid g3' }, h('label', { class: 'f' }, t('co.wantMarkup'), mk), h('label', { class: 'f' }, t('co.wantMargin'), mg), h('label', { class: 'f' }, t('co.competitor') + ' £', comp)), h('div', { class: 'row between' }, t('co.sell'), out), info),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('co.usePrice'), { kind: 'primary', onclick: () => { if (price) e.setPrice(price); close(); } })] });
  }

  // approved expenses that belong to no shipment yet
  async function linkExpense() {
    const list = (await api.get('/expenses?status=approved')).items.filter(x => !x.container_id && !x.export_id);
    const m = modal({ title: t('co.linkExp'), wide: true, body: list.length ? table([{ label: t('ord.code'), render: x => h('b', {}, x.code) }, { label: t('common.date'), render: x => fmtDate(x.expense_date) }, { label: t('ex.vendor'), render: x => x.vendor }, { label: t('ex.category'), render: x => t('ex.cat_' + x.category) },
      { label: t('ex.net'), render: x => money(x.cost_p), align: 'end' }, { label: '', render: x => btn(t('co.linkBtn'), { small: true, kind: 'primary', onclick: async () => { try { if (!await keep()) return; await api.post(`/expenses/${x.id}/link`, { container_id: +id }); toast(t('co.linked', { code: x.code }), 'ok'); m.close(); ctx.reload(); } catch (e) { toast(errMsg(e), 'bad'); } } }) }], list) : empty('🧾', t('co.noFreeExp')) });
  }
  // the page is drawn again after linking, so what was typed is saved first
  async function keep() { await put(draftOf(read())); return true; }
  const unlink = async (ev, x) => { ev.preventDefault(); ev.stopPropagation(); try { if (!await keep()) return; await api.post(`/expenses/${x.expense_id}/link`, { container_id: null }); ctx.reload(); } catch (e) { toast(errMsg(e), 'bad'); } };

  let calcSeq = 0;
  async function calc() {
    if (locked) return paint({ lines: c.items, units: c.units, goods_p: c.goods_p, extra_p: c.extra_p, ship_p: c.ship_p, other_p: c.other_p, landed_p: c.landed_p, uplift_pct: c.uplift_pct, revenue_p: c.revenue_p, profit_p: c.profit_p + c.late_p });
    const now = read(), seq = ++calcSeq;
    remember(); showTodo(now);
    lines.forEach(e => { if (!now.ready.includes(e)) clear(e.out); });
    if (!now.ready.length) { clear(totals); return now; }
    try {
      const r = await api.post('/admin/containers/preview', now.data);
      if (seq !== calcSeq) return;
      const filled = now.readyCosts;
      costs.forEach(e => clear(e.gbp)); filled.forEach((e, i) => { if (r.costs[i]) e.gbp.textContent = '= ' + money(r.costs[i].amount_p); });
      paint(r, now.ready);
      return now;
    } catch (e) { if (seq === calcSeq) { clear(totals).append(h('div', { class: 'notice bad' }, errMsg(e))); } }
  }
  for (const el of [basis]) el.addEventListener('change', calc);

  async function save() {
    const now = read();
    if (!now.typed) { toast(t('co.nothing'), 'bad'); return point(lines[0]?.p); }
    try {
      const r = await put(draftOf(now));
      toast(now.todo.length ? t('co.savedPart', { n: now.todo.length }) : t('co.saved'), 'ok');
      if (r.id !== +id) ctx.nav('costing/' + r.id); else ctx.reload();
    } catch (e) { toast(errMsg(e), 'bad'); }
  }
  async function receive() {
    const pl = complete();
    if (!pl) return;
    if (!await confirmBox(t('co.receiveConfirm', { code: c ? c.code : '' }), { okLabel: t('co.receiveBtn') })) return;
    try {
      const saved = await put(pl);
      const r = await api.post(`/admin/containers/${saved.id}/receive`);
      toast(t('co.receivedOk', { code: r.code }), 'ok'); ctx.refreshBadge(); if (saved.id !== +id) ctx.nav('costing/' + saved.id); else ctx.reload();
    } catch (e) { toast(errMsg(e), 'bad'); }
  }
  async function remove() {
    if (!await confirmBox(t('co.deleteConfirm'), { danger: true })) return;
    try { await api.del('/admin/containers/' + id); closed = true; local.del(id); local.del('saved.' + id); ctx.nav('costing'); } catch (e) { toast(errMsg(e), 'bad'); }
  }

  async function applyPrices() {
    const pl = locked ? null : complete();
    if (!locked && !pl) return;
    if (!await confirmBox(t('co.applyConfirm'), { okLabel: t('co.applyPrices') })) return;
    try {
      if (pl) await put(pl);
      const r = await api.post(`/admin/containers/${id}/apply-prices`); toast(t('co.applied', { n: r.updated }), 'ok'); ctx.reload();
    } catch (e) { toast(errMsg(e), 'bad'); }
  }
  const exps = c ? [...c.expenses, ...c.late_expenses.map(x => Object.assign({ late: true }, x))] : [];
  const expBox = !c ? null : h('div', { class: 'card stack' }, h('div', { class: 'row between' }, h('h2', {}, t('co.fromExpenses')), h('div', { class: 'row' }, locked ? null : btn(t('co.linkExp'), { small: true, icon: 'link', onclick: linkExpense }), h('a', { class: 'btn sm', href: '#/expenses/new' }, svg('plus'), t('ex.new')))),
    h('div', { class: 'muted small' }, t(locked ? 'co.fromExpensesLocked' : 'co.fromExpensesHelp')),
    exps.map(x => h('a', { class: 'row between', href: '#/expenses/' + x.expense_id }, h('span', {}, h('b', {}, x.expense_code), ` · ${t('co.kind_' + x.kind)} · ${x.note || ''}`, x.late ? [' ', pill(t('co.lateTag'), 'warn')] : null), h('span', { class: 'row' }, h('b', { class: 'num' }, money(x.amount_p)), locked ? null : btn(t('co.unlink'), { small: true, onclick: ev => unlink(ev, x) })))),
    !exps.length ? h('div', { class: 'muted' }, t('co.noExpenses')) : null,
    c.pending_expenses ? h('div', { class: 'notice warn' }, t('co.pendingExp', { n: c.pending_expenses, amount: money(c.pending_expenses_p) }), ' ', h('a', { href: '#/expenses?status=pending' }, t('nav.expenses'))) : null);

  if (form0) { (form0.lines || []).forEach(x => addLine(null, x)); (form0.costs || []).forEach(x => addCost(null, x.kind === 'freight', x)); }
  else if (c) { c.items.forEach(x => addLine(x)); c.costs.forEach(x => addCost(x)); }
  const restart = () => { closed = true; local.del(id); ctx.reload(); };
  const keptNote = !kept ? null : isNew ? h('div', { class: 'notice row between' }, h('span', {}, t('co.restored')), btn(t('co.startOver'), { small: true, onclick: async () => { if (await confirmBox(t('co.startOverConfirm'), { danger: true })) restart(); } }))
    : h('div', { class: 'notice warn row between' }, h('span', {}, t('co.unsaved')), h('div', { class: 'row' }, btn(t('co.useUnsaved'), { small: true, kind: 'primary', onclick: async () => { try { c.form = kept; await api.put('/admin/containers/' + id, Object.assign({ items: [], costs: [], form: kept }, kept, { fx: {}, goods_currency: 'GBP' })); restart(); } catch (e) { toast(errMsg(e), 'bad'); } } }), btn(t('co.dropUnsaved'), { small: true, onclick: restart })));
  if (!lines.length) { addLine(); addLine(); }
  if (!costs.some(e => e.k.value === 'freight') && !locked) addCost(null, true);
  if (!costs.some(e => e.k.value !== 'freight') && !locked) addCost();

  const dl = h('datalist', { id: 'cplist' }, products.map(s => h('option', { value: label(s) })));
  view.append(h('div', { class: 'stack costing', oninput: remember, onchange: remember }, dl, keptNote,
    h('div', { class: 'row' }, btn(t('co.back'), { onclick: () => ctx.nav('costing') }),
      c ? h('span', {}, pill(t(c.form ? 'co.incomplete' : 'co.' + c.status), locked ? 'ok' : 'warn')) : null,
      locked && c.receipt_code ? h('span', { class: 'muted' }, t('co.receipt'), ': ', h('b', {}, c.receipt_code)) : null),
    locked ? h('div', { class: 'notice' }, t('co.locked')) : h('div', { class: 'notice' }, t('co.help'), ' ', t('co.vatNote')),
    h('div', { class: 'card stack' }, h('div', { class: 'grid g2' },
      h('label', { class: 'f' }, t('co.supplier'), supplier), h('label', { class: 'f' }, t('co.reference'), reference),
      h('label', { class: 'f' }, t('co.arrival'), arrival), h('label', { class: 'f' }, t('co.basis'), basis), h('label', { class: 'f' }, t('co.goodsCur'), goodsCur)),
      h('label', { class: 'f' }, t('ord.note'), note)),
    fxCard,
    h('div', { class: 'card stack' }, h('h2', {}, t('co.products')), lineBox, locked ? null : btn(t('co.addLine'), { small: true, icon: 'plus', onclick: () => addLine() })),
    h('div', { class: 'card stack' }, h('h2', {}, t('co.shipping')), h('div', { class: 'muted small' }, t('co.shippingHelp')), shipBox, locked ? null : btn(t('co.addShip'), { small: true, icon: 'plus', onclick: () => addCost(null, true) })),
    h('div', { class: 'card stack' }, h('h2', {}, t('co.costs')), costBox, locked ? null : btn(t('co.addCost'), { small: true, icon: 'plus', onclick: () => addCost() })),
    expBox,
    h('div', { class: 'card' }, h('h2', {}, t('co.totals')), todoBox, totals, h('div', { class: 'muted small', style: { marginTop: '8px' } }, t('co.profitNote'))),
    !isNew ? h('div', { class: 'row' }, h('a', { class: 'btn', href: `/api/v1/admin/containers/${id}/sheet`, download: '' }, svg('download'), t('co.sheet')), btn(t('co.applyPrices'), { icon: 'pricing', onclick: applyPrices })) : null,
    locked ? null : h('div', { class: 'row' }, btn(t('co.calc'), { icon: 'refresh', onclick: async () => { const now = await calc(); if (!now) return; if (!now.typed) { toast(t('co.nothing'), 'bad'); return point(lines[0]?.p); } if (now.todo.length) { toast(now.todo[0].text, 'bad'); point(now.todo[0].el); } else totals.scrollIntoView({ block: 'center' }); } }), btn(t('co.saveDraft'), { kind: 'primary', icon: 'check', onclick: save }),
      btn(t('co.receiveBtn'), { icon: 'inventory', onclick: receive }), !isNew ? btn(t('common.delete'), { kind: 'danger', icon: 'trash', onclick: remove }) : null)));
  await needRates();
}
