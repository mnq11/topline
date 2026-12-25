import { t, getLang } from '../i18n.js';
import { stepper } from '../stepper.js';
import { cartLines, saveCart, setQty, qtyOf } from '../cart.js';
import { scanProducts, openScanner } from '../scanner.js';
import { bigPicture } from '../zoompic.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, money, poundsToPence, penceToPounds, badge, pill, toast, modal, debounce, empty, CAT_EMOJI, catName, customerLabel, spinner, clear, table, fmtDate, UNITS, setProductImages } from '../ui.js';

// nearest date of the stock on sale: a warning when it is close, plain text otherwise
function expiry(p) {
  if (!p.expiry_date) return null;
  const text = t(p.expiry_state === 'expired' ? 'exp.was' : 'exp.on', { d: fmtDate(p.expiry_date) });
  return h('div', { class: 'exp' }, ['expired', 'expiring'].includes(p.expiry_state) ? pill(text, p.expiry_state === 'expired' ? 'bad' : 'warn') : h('span', { class: 'muted small' }, text));
}
const dueSoon = p => ['expired', 'expiring'].includes(p.expiry_state);

function availability(a) { return a <= 0 ? 'on_request' : a <= 10 ? 'low' : 'in_stock'; }

export function productImage(p, onZoom) {
  const el = h('div', { class: 'img' }, p.image ? h('img', { src: p.image, alt: '', loading: 'lazy' }) : (CAT_EMOJI[p.category] || '📦'),
    h('span', { class: 'sku' }, p.sku));
  if (onZoom) {
    el.classList.add('zoomable'); el.tabIndex = 0; el.setAttribute('role', 'button'); el.setAttribute('aria-label', t('pic.zoom') + ': ' + p.name);
    el.addEventListener('click', onZoom);
    el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onZoom(); } });
  }
  return el;
}

export default async function (view, params, ctx) {
  const { S } = ctx, role = S.user.role, isAdmin = role === 'admin', staff = role !== 'customer';
  ctx.setTitle(t('nav.catalog'));
  let asId = params.query.get('as') || '';
  const customers = staff ? await api.get('/accounts?role=customer&status=active') : [];
  const st = { q: '', cat: 'all', inactive: false };
  let products = [];
  const units = new Map(), chosen = new Map();              // main product -> its further units; main product -> the unit picked on its card
  const grid = h('div', { class: 'products' });
  const chipsBox = h('div', { class: 'chips' });
  const info = h('div', { class: 'muted small' });
  const rawMode = () => isAdmin && !asId;

  async function load() {
    clear(grid).append(spinner());
    if (rawMode()) {
      const rows = await api.get('/admin/products');
      products = rows.map(r => Object.assign(r, { category: r.category_slug, unit_price_p: r.base_price_p, tiers: [],
        available: (r.on_hand || 0) - (r.reserved || 0) }));
      const by = new Map(products.map(p => [p.id, p])), own = new Map(products.map(p => [p.id, Math.max(p.available, 0)]));
      const free = p => own.get(p.id) + (p.source_id && by.has(p.source_id) ? free(by.get(p.source_id)) * p.source_qty : 0);      // pieces still inside unopened cartons count
      products.forEach(p => { if (p.source_id) p.available = free(p); p.availability = availability(p.available); });
    } else {
      products = await api.get('/products' + (asId ? '?for_account_id=' + asId : ''));
    }
    setProductImages(products); draw();
  }

  function draw() {
    const q = st.q.trim().toLowerCase();
    // the further sale units of a product stand on its card; alone only when the main product is not shown to this viewer
    const shown = new Map(products.map(p => [p.id, p])); units.clear();
    products.filter(p => p.root_id && shown.has(p.root_id) && p.active !== 0).forEach(p => units.set(p.root_id, [...(units.get(p.root_id) || []), p].sort((a, b) => a.root_qty - b.root_qty)));
    const main = products.filter(p => !(p.root_id && shown.has(p.root_id)));
    const list = main.filter(p => (st.inactive || p.active !== 0) && (st.cat === 'all' || (st.cat === 'soon' ? dueSoon(p) : p.category === st.cat)) &&
      (!q || [p, ...(units.get(p.id) || [])].some(u => [u.name, u.sku, u.name_ar, u.barcode, u.carton_barcode].some(x => String(x || '').toLowerCase().includes(q)))));
    if (st.cat === 'soon') list.sort((a, b) => a.expiry_date.localeCompare(b.expiry_date));
    const soon = main.filter(p => p.active !== 0 && dueSoon(p)).length;
    const cats = new Map();
    main.filter(p => st.inactive || p.active !== 0).forEach(p => { const c = cats.get(p.category) || { n: 0, p }; c.n++; cats.set(p.category, c); });
    clear(chipsBox).append(h('button', { class: 'chip ' + (st.cat === 'all' ? 'on' : ''), onclick: () => { st.cat = 'all'; draw(); } }, t('common.all'), h('span', { class: 'n' }, main.length)),
      ...(soon ? [h('button', { class: 'chip ' + (st.cat === 'soon' ? 'on' : ''), onclick: () => { st.cat = 'soon'; draw(); } }, '⏳ ' + t('exp.soon'), h('span', { class: 'n' }, soon))] : []),
      ...[...cats.entries()].map(([slug, c]) => h('button', { class: 'chip ' + (st.cat === slug ? 'on' : ''), onclick: () => { st.cat = slug; draw(); } }, (CAT_EMOJI[slug] || '') + ' ' + catName(c.p), h('span', { class: 'n' }, c.n))));
    info.textContent = t('cat.count', { n: list.length });
    clear(grid);
    if (!list.length) grid.append(empty('🔎', t('common.noResults')));
    list.forEach(p => grid.append(card(p)));
  }

  function quickView(p) {
    const tiers = (p.tiers || []).map(x => h('span', { class: 'tier' }, `${x.min_qty}+ → ${money(x.unit_price_p)}`));
    modal({ title: p.name, body: h('div', { class: 'stack', style: { alignItems: 'center', textAlign: 'center' } },
      bigPicture(p),
      h('div', { class: 'muted', dir: 'ltr' }, p.sku + (p.pack_desc ? ' · ' + p.pack_desc : '')),
      h('div', { class: 'price', style: { fontSize: '24px', fontWeight: 800 } }, money(p.unit_price_p), ' ', h('small', {}, '/ ' + t('unit.' + p.sale_unit))),
      tiers.length ? h('div', { class: 'tiers' }, tiers) : null, expiry(p),
      h('div', {}, badge('avail', p.availability))) });
  }

  function card(root) {
    const more = units.get(root.id) || [], all = [root, ...more];
    const p = all.find(u => u.id === chosen.get(root.id)) || root;
    const pick = more.length ? h('div', { class: 'units', role: 'group', 'aria-label': t('un.pick') }, all.map(u => h('button', { type: 'button', class: 'unit' + (u === p ? ' on' : ''), 'aria-pressed': String(u === p),
      onclick: () => { chosen.set(root.id, u.id); const next = card(root); el.replaceWith(next); next.querySelector('.unit.on').focus({ preventScroll: true }); } }, t('unit.' + u.sale_unit), h('b', { dir: 'ltr' }, money(u.unit_price_p)), qtyOf(u) ? h('i', { class: 'num' }, qtyOf(u)) : null))) : null;
    const showAvail = staff && p.available !== undefined;
    const tiers = (p.tiers || []).map(x => h('span', { class: 'tier' }, `${x.min_qty}+ → ${money(x.unit_price_p)}`));
    const el = h('div', { class: 'prod' + (p.active === 0 ? ' off' : '') },
      productImage(p, () => quickView(p)),
      h('div', { class: 'body' },
        h('div', { class: 'name' }, root.name), h('div', { class: 'pack', style: p !== root && getLang() === 'ar' ? { direction: 'rtl' } : {} }, p !== root ? t('un.per', { n: p.root_qty, unit: t('unit.' + p.sale_unit), main: t('unit.' + root.sale_unit) }) : p.pack_desc || (p.units_per_carton ? p.units_per_carton + ' pcs' : '')), expiry(p), pick,
        h('div', { class: 'price' }, money(p.unit_price_p), ' ', h('small', {}, '/ ' + t('unit.' + p.sale_unit))),
        p.price_source && p.price_source !== 'base' ? h('div', {}, pill(p.price_label === 'Distributor price' ? t('dp.distPrice') : p.price_label || t('cat.special'), 'info')) : null,
        tiers.length ? h('div', { class: 'tiers' }, tiers) : null,
        p.rule_count ? h('div', { class: 'muted tiny' }, t('cat.rules', { n: p.rule_count })) : null,
        h('div', { class: 'foot' }, badge('avail', p.availability), showAvail ? h('span', { class: 'muted small num' }, t('cat.available', { n: p.available })) : null),
        p.active !== 0 ? stepper(p, (n, before) => inCart(p, n, before), { addButton: true }) : null,
        staff ? h('div', { class: 'row' },
          rawMode() ? btn(t('common.edit'), { small: true, icon: 'edit', onclick: () => editProduct(root) }) : null,
          rawMode() ? btn(t('dp.pricesBtn'), { small: true, icon: 'pricing', onclick: () => adminPrices(p) }) : null,
          role === 'distributor' ? btn(t('common.edit'), { small: true, icon: 'edit', onclick: () => distributorEdit(p) }) : null,
          p.active === 0 ? pill(t('cat.inactive'), 'bad') : null) : null));
    return el;
  }

  const goCart = h('button', { class: 'btn primary cartfab', type: 'button', onclick: () => ctx.nav('cart') });
  function fab() { const n = cartLines(); goCart.hidden = !n; goCart.replaceChildren(svg('cart'), t('cart.view', { n })); }
  function inCart(p, n, before) {
    if (n && asId && String(S.cart.customerId) !== String(asId) && (!S.cart.customerId || cartLines() === 1)) { S.cart.customerId = asId; saveCart(); }
    if (n && !before) toast(t('cart.added', { name: p.name, n }), 'ok', { label: t('cart.open'), onclick: () => ctx.nav('cart') });
    fab();
  }
  const scan = () => scanProducts(ctx, { onProduct: (sp, r) => {
    const p = products.find(x => x.id === sp.id && x.active !== 0); if (!p) throw Object.assign(new Error('x'), { status: 404, code: 'product_unavailable' });
    const before = qtyOf(p), n = setQty(p, before + (r.qty || 1)); inCart(p, n, 1); draw(); return t('scan.inCart', { n });
  } });

  // Distributor: product description + a price per own customer
  async function distributorEdit(p) {
    const d = await api.get(`/products/${p.id}/customer-prices`), pr = d.product, f = {};
    const lab = (k, label, el) => { f[k] = el; return h('label', { class: 'f' }, label, el); };
    const v = x => x == null ? '' : x;
    const rows = d.customers.map(c => ({ c, el: h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: penceToPounds(c.normal_p), value: c.price_p != null ? penceToPounds(c.price_p) : '', 'aria-label': t('dp.priceFor', { name: c.name }) }) }));
    const all = h('input', { inputmode: 'decimal', dir: 'ltr', 'aria-label': t('dp.sameForAll') });
    modal({ title: pr.name, wide: true, body: h('div', { class: 'stack' }, h('h3', {}, t('dp.prices')), h('div', { class: 'muted small' }, t('dp.pricesHelp', { price: money(d.floor_p) })),
      rows.length ? [h('div', { class: 'row' }, h('span', {}, t('dp.sameForAll')), h('div', { style: { width: '120px' } }, all), btn(t('dp.fill'), { small: true, onclick: () => rows.forEach(r => { r.el.value = all.value; }) })),
        table([{ label: t('ord.customer'), render: r => h('span', {}, r.c.name, r.c.other_rules ? h('div', { class: 'muted tiny' }, t('dp.otherRules', { n: r.c.other_rules, price: money(r.c.effective_p) })) : null) },
          { label: t('dp.normal'), render: r => money(r.c.normal_p), align: 'end' }, { label: t('dp.special') + ' £', render: r => r.el, align: 'end' }], rows)] : h('div', { class: 'notice' }, t('dp.noCustomers')),
      p.root_id ? lab('min_order_qty', t('cat.minOrder'), h('input', { type: 'number', min: 1, value: pr.min_order_qty, dir: 'ltr' })) : [h('h3', {}, t('dp.details')), h('div', { class: 'grid g2' }, lab('name', t('inv.product'), h('input', { value: pr.name, dir: 'ltr' })), lab('name_ar', t('dp.nameAr'), h('input', { value: v(pr.name_ar), dir: 'rtl' })),
        lab('pack_desc', t('cat.pack'), h('input', { value: v(pr.pack_desc), dir: 'ltr' })), lab('units_per_carton', t('cat.unitsPerCarton'), h('input', { type: 'number', min: 1, value: v(pr.units_per_carton), dir: 'ltr' })),
        lab('min_order_qty', t('cat.minOrder'), h('input', { type: 'number', min: 1, value: pr.min_order_qty, dir: 'ltr' }))), h('div', { class: 'muted small' }, t('dp.detailsHelp'))]),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const prices = rows.map(r => ({ account_id: r.c.id, unit_price_p: r.el.value.trim() ? poundsToPence(r.el.value) : null }));
        if (prices.some(x => Number.isNaN(x.unit_price_p))) return toast(t('err.invalid_price'), 'bad');
        try { await api.put(`/products/${p.id}/customer-prices`, { prices }); await api.patch('/products/' + p.id, Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]))); toast(t('common.saved'), 'ok'); close(); load(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      } })] });
  }

  // Administrator: one price per distributor (the lowest the distributor may sell at) and one per customer
  async function adminPrices(p) {
    const body = h('div', { class: 'stack' }), tabs = h('div', { class: 'tabs' }); let kind = 'distributors', rows = [];
    async function show() {
      clear(tabs).append(...['distributors', 'customers'].map(k => h('button', { class: 'tab ' + (kind === k ? 'on' : ''), onclick: () => { kind = k; show(); } }, t('dp.tab_' + k))));
      const d = await api.get(`/products/${p.id}/customer-prices` + (kind === 'distributors' ? '?for=distributors' : ''));
      rows = d.customers.map(c => ({ c, el: h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: penceToPounds(c.normal_p), value: c.price_p != null ? penceToPounds(c.price_p) : '', 'aria-label': t('dp.priceFor', { name: c.name }) }) }));
      clear(body).append(tabs, h('div', { class: 'muted small' }, t('dp.help_' + kind, { price: money(p.unit_price_p) })), rows.length ? table([{ label: t(kind === 'distributors' ? 'role.distributor' : 'ord.customer'), render: r => r.c.name },
        { label: t('dp.normal'), render: r => money(r.c.normal_p), align: 'end' }, { label: t(kind === 'distributors' ? 'dp.distPrice' : 'dp.special') + ' £', render: r => r.el, align: 'end' }], rows) : h('div', { class: 'notice' }, t('common.noResults')));
    }
    await show();
    modal({ title: t('dp.pricesBtn') + ' — ' + p.name, wide: true, body, footer: close => [btn(t('common.close'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
      const prices = rows.map(r => ({ account_id: r.c.id, unit_price_p: r.el.value.trim() ? poundsToPence(r.el.value) : null }));
      if (prices.some(x => Number.isNaN(x.unit_price_p))) return toast(t('err.invalid_price'), 'bad');
      try { const r = await api.put(`/products/${p.id}/customer-prices` + (kind === 'distributors' ? '?for=distributors' : ''), { prices }); toast(t('common.saved'), 'ok'); if (r.below?.length) toast(t('dp.below', { list: r.below.join('، ') }), 'bad'); show(); }
      catch (e) { toast(errMsg(e), 'bad'); }
    } })] });
  }

  async function editProduct(p) {
    const isNew = !p;
    const rules = isNew ? [] : await api.get(`/admin/products/${p.id}/price-rules`);
    const accts = await api.get('/accounts');
    const cats = await api.get('/categories');
    const f = {};
    const field = (key, label, input) => { f[key] = input; return h('label', { class: 'f' }, label, input); };
    const v = x => x == null ? '' : x;
    const body = h('div', { class: 'stack' });
    const basic = h('div', { class: 'grid g2' },
      isNew ? field('sku', 'SKU', h('input', { dir: 'ltr', placeholder: 'e.g. SN-021' })) : null,
      isNew ? field('category', t('inv.category'), h('select', {}, cats.map(c => h('option', { value: c.slug }, getLang() === 'ar' ? c.name_ar : c.name_en)))) : null,
      field('name', t('inv.product'), h('input', { value: v(p && p.name), dir: 'ltr' })),
      field('name_ar', t('dp.nameAr'), h('input', { value: v(p && p.name_ar), dir: 'rtl' })),
      field('pack_desc', t('cat.pack'), h('input', { value: v(p && p.pack_desc), dir: 'ltr' })),
      field('base_price', t('cat.basePrice') + ' (£)', h('input', { value: p ? penceToPounds(p.base_price_p) : '', inputmode: 'decimal', dir: 'ltr' })),
      field('sale_unit', t('cat.saleUnit'), h('select', {}, UNITS.map(u => h('option', { value: u, selected: (p ? p.sale_unit : 'carton') === u }, t('unit.' + u))))),
      field('units_per_carton', t('cat.unitsPerCarton'), h('input', { type: 'number', min: 1, value: v(p && p.units_per_carton), dir: 'ltr' })),
      field('vat_rate', t('cat.vat'), h('input', { type: 'number', min: 0, max: 100, value: v(p ? p.vat_rate : 0), dir: 'ltr' })),
      field('min_order_qty', t('cat.minOrder'), h('input', { type: 'number', min: 1, value: v(p ? p.min_order_qty : 1), dir: 'ltr' })),
      field('expiry_date', t('exp.date'), h('input', { type: 'date', value: v(p && p.own_expiry_date), dir: 'ltr' })),
      field('notes', t('cat.notes'), h('input', { value: v(p && p.notes) })));
    f.expiry_date.after(h('span', { class: 'hint' }, p && p.expiry_date && p.expiry_date !== p.own_expiry_date ? t('exp.fromBatch', { d: fmtDate(p.expiry_date) }) : t('exp.hint')));
    // barcodes: typed, read by a hand scanner, or read with the camera
    const code = (key, label, hint) => {
      const el = f[key] = h('input', { value: v(p && p[key]), dir: 'ltr', autocomplete: 'off', inputmode: 'text', onkeydown: e => { if (e.key === 'Enter') e.preventDefault(); } });
      const read = () => { const m = openScanner({ title: label, onCode: c => { el.value = c; m.close(); } }); };
      return h('div', { class: 'f' }, h('label', { class: 'f' }, label, el), h('div', { class: 'muted small' }, hint), h('div', {}, btn(t('scan.open'), { small: true, icon: 'scan', onclick: read })));
    };
    const codes = h('div', { class: 'stack' }, h('h3', {}, t('bc.title')), h('div', { class: 'muted small' }, t('bc.help')),
      h('div', { class: 'grid g2' }, code('barcode', t('wo.barcodeUnit'), t('bc.unitHint')), code('carton_barcode', t('wo.barcodeCarton'), t('wo.cartonHint'))));
    f.active = h('input', { type: 'checkbox', checked: p ? p.active !== 0 : true });
    // further sale units: each with its own price and barcode, opened from the stock of the main unit
    const unitBox = h('div', {}), unitRows = [], mainUnit = () => t('unit.' + f.sale_unit.value);
    const KG = { half_kg: 2, quarter_kg: 4, g100: 10 };
    const addUnit = u => {
      const unit = h('select', {}, UNITS.map(x => h('option', { value: x, selected: x === u.sale_unit }, t('unit.' + x))));
      const qty = h('input', { type: 'number', min: 2, value: v(u.root_qty), dir: 'ltr', inputmode: 'numeric' }), qtyLabel = h('span', {});
      const price = h('input', { value: u.base_price_p != null ? penceToPounds(u.base_price_p) : '', inputmode: 'decimal', dir: 'ltr' });
      const dist = h('input', { value: u.dist_price_p != null ? penceToPounds(u.dist_price_p) : '', inputmode: 'decimal', dir: 'ltr' });
      const bc = h('input', { value: v(u.barcode), dir: 'ltr', autocomplete: 'off', onkeydown: e => { if (e.key === 'Enter') e.preventDefault(); } });
      const relabel = () => { qtyLabel.textContent = t('un.howMany', { unit: t('unit.' + unit.value), main: mainUnit() }); };
      const guess = () => { if (!qty.value) { if (unit.value === 'piece') qty.value = f.units_per_carton.value; else if (KG[unit.value] && f.sale_unit.value === 'kg') qty.value = KG[unit.value]; } relabel(); };
      unit.addEventListener('change', guess); f.sale_unit.addEventListener('change', relabel); guess();
      const read = () => { const m = openScanner({ title: t('un.barcode'), onCode: c => { bc.value = c; m.close(); } }); };
      const row = h('div', { class: 'unitRow' }, h('label', { class: 'f' }, t('un.unit'), unit), h('label', { class: 'f' }, qtyLabel, qty), h('label', { class: 'f' }, t('un.price') + ' £', price), h('label', { class: 'f' }, t('dp.distPrice') + ' £', dist),
        h('label', { class: 'f' }, t('un.barcode'), bc), h('div', { class: 'row nw' }, h('button', { class: 'iconbtn', type: 'button', title: t('scan.open'), 'aria-label': t('scan.open'), onclick: read }, svg('scan')),
          h('button', { class: 'iconbtn', type: 'button', title: t('common.delete'), 'aria-label': t('common.delete'), onclick: () => { row.remove(); unitRows.splice(unitRows.indexOf(entry), 1); } }, svg('trash'))));
      const entry = { get: () => ({ sale_unit: unit.value, qty: +qty.value, price_p: poundsToPence(price.value), dist_price_p: dist.value.trim() ? poundsToPence(dist.value) : null, barcode: bc.value }) };
      unitRows.push(entry); unitBox.append(row);
    };
    (p ? products.filter(u => u.root_id === p.id && u.active !== 0).sort((a, b) => a.root_qty - b.root_qty) : []).forEach(addUnit);
    const unitSec = p && p.root_id ? null : h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('h3', {}, t('un.title')), btn(t('un.add'), { small: true, icon: 'plus', onclick: () => {
      const used = [f.sale_unit.value, ...unitRows.map(r => r.get().sale_unit)]; addUnit({ sale_unit: (f.sale_unit.value === 'kg' ? ['half_kg', 'quarter_kg'] : f.sale_unit.value === 'sack' ? ['kg', 'half_kg'] : ['piece']).concat(UNITS).find(x => !used.includes(x)) }); } })),
      h('div', { class: 'muted small' }, t('un.help')), unitBox);
    body.append(basic, unitSec || '', codes, h('label', { class: 'check' }, f.active, t('cat.activeLabel')));

    const ruleBox = h('div', {});
    const ruleRows = [];
    const addRule = r => {
      const scope = h('select', {}, h('option', { value: '' }, t('rule.all')), h('option', { value: 'distributor' }, t('rule.distributors')), h('option', { value: 'customer' }, t('rule.customers')),
        h('optgroup', { label: t('rule.specific') }, accts.filter(a => a.role !== 'admin').map(a => h('option', { value: 'a:' + a.id }, (a.business_name || a.name) + ' (' + t('role.' + a.role) + ')'))));
      scope.value = r.account_id ? 'a:' + r.account_id : (r.role_scope || '');
      const min = h('input', { type: 'number', min: 1, value: r.min_qty || 1, dir: 'ltr' });
      const price = h('input', { value: r.unit_price_p != null ? penceToPounds(r.unit_price_p) : '', inputmode: 'decimal', dir: 'ltr' });
      const from = h('input', { type: 'date', value: r.valid_from || '' }), to = h('input', { type: 'date', value: r.valid_to || '' });
      const label = h('input', { value: r.label || '' });
      const row = h('div', { class: 'ruleRow' },
        h('label', { class: 'f' }, t('rule.appliesTo'), scope), h('label', { class: 'f' }, t('rule.minQty'), min), h('label', { class: 'f' }, t('rule.price') + ' £', price),
        h('label', { class: 'f' }, t('rule.from'), from), h('label', { class: 'f' }, t('rule.to'), to), h('label', { class: 'f' }, t('rule.label'), label),
        h('button', { class: 'iconbtn', type: 'button', title: t('common.delete'), onclick: () => { row.remove(); ruleRows.splice(ruleRows.indexOf(entry), 1); } }, svg('trash')));
      const entry = { get: () => {
        const sv = scope.value;
        return { account_id: sv.startsWith('a:') ? +sv.slice(2) : null, role_scope: sv && !sv.startsWith('a:') ? sv : null, min_qty: +min.value || 1,
          unit_price_p: poundsToPence(price.value), valid_from: from.value || null, valid_to: to.value || null, label: label.value || null };
      } };
      ruleRows.push(entry); ruleBox.append(row);
    };
    rules.forEach(addRule);
    body.append(h('div', { class: 'row between' }, h('h3', {}, t('rule.title')), btn(t('rule.add'), { small: true, icon: 'plus', onclick: () => addRule({}) })),
      h('div', { class: 'muted small' }, t('rule.help')), ruleBox);

    modal({
      title: isNew ? t('cat.newProduct') : p.name, body, wide: true,
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        try {
          const data = { name: f.name.value, name_ar: f.name_ar.value, units_per_pallet: p && p.units_per_pallet, cost_p: p && p.cost_p, pack_desc: f.pack_desc.value, base_price_p: poundsToPence(f.base_price.value), sale_unit: f.sale_unit.value,
            units_per_carton: f.units_per_carton.value, vat_rate: f.vat_rate.value, min_order_qty: f.min_order_qty.value, notes: f.notes.value, active: f.active.checked ? 1 : 0, image: p && p.image,
            expiry_date: f.expiry_date.value, barcode: f.barcode.value, carton_barcode: f.carton_barcode.value };
          if (!(data.base_price_p >= 0)) throw Object.assign(new Error('x'), { status: 400, code: 'invalid_price' });
          if (unitSec) {
            data.units = unitRows.map(r => r.get());
            if (data.units.some(u => !(u.qty >= 2))) throw Object.assign(new Error('x'), { status: 400, code: 'invalid_unit_qty' });
            if (data.units.some(u => !(u.price_p > 0) || Number.isNaN(u.dist_price_p))) throw Object.assign(new Error('x'), { status: 400, code: 'invalid_price' });
          }
          let id = p && p.id;
          if (isNew) { Object.assign(data, { sku: f.sku.value, category: f.category.value }); id = (await api.post('/admin/products', data)).id; }
          else await api.put('/admin/products/' + id, data);
          const rs = ruleRows.map(r => r.get());
          if (rs.some(r => !(r.unit_price_p >= 0))) throw Object.assign(new Error('x'), { status: 400, code: 'invalid_rule' });
          await api.put(`/admin/products/${id}/price-rules`, { rules: rs });
          toast(t('common.saved'), 'ok'); close(); load();
        } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  // Catalogue for one customer: whose prices, which categories, how the pages look
  function exportMenu() {
    const cats = [...new Map(products.filter(p => p.active !== 0).map(p => [p.category, catName(p)]))];
    const who = staff ? h('select', {}, h('option', { value: '' }, t(isAdmin ? 'cat.viewAdmin' : 'cat.viewMine')), customers.map(c => h('option', { value: c.id, selected: String(c.id) === String(asId || S.cart.customerId) }, c.business_name || c.name))) : null;
    const cols = h('select', {}, h('option', { value: 3 }, t('cat.grid3')), h('option', { value: 4 }, t('cat.grid4')));
    const dividers = h('input', { type: 'checkbox', checked: true }), breaks = h('input', { type: 'checkbox', checked: true }), standard = h('input', { type: 'checkbox' });
    const allowed = S.settings.show_expiry_customers === '1', dates = h('input', { type: 'checkbox', checked: allowed }), dateRow = staff ? h('label', { class: 'check' }, dates, t('exp.inCatalogue')) : null;
    const picks = cats.map(([slug, name]) => ({ slug, name, x: h('input', { type: 'checkbox', checked: st.cat === 'all' || st.cat === slug }) }));
    const stdRow = h('label', { class: 'check' }, standard, t('cat.standard')), own = h('div', { class: 'notice warn' }, t('cat.ownPrices'));
    const open = h('a', { class: 'btn primary', target: '_blank' }, svg('catalog'), t('cat.openCatalogue')), csv = h('a', { class: 'btn' }, svg('download'), t('cat.exportCsv'));
    const link = () => {
      const q = new URLSearchParams({ cols: cols.value, breaks: breaks.checked ? 1 : 0, dividers: dividers.checked ? 1 : 0 }), sel = picks.filter(p => p.x.checked), acc = who ? who.value : '';
      if (acc) q.set('for_account_id', acc);
      if (sel.length < picks.length) q.set('cats', sel.map(p => p.slug).join(','));
      if (standard.checked && (acc || !staff)) q.set('standard', 1);
      if (staff) { dateRow.hidden = !!acc && role === 'distributor' && !allowed; if (dates.checked && !dateRow.hidden) q.set('expiry', 1); }
      stdRow.hidden = staff && !acc; own.hidden = role !== 'distributor' || !!acc; breaks.disabled = dividers.checked;
      open.href = '/api/v1/catalogs/export?format=html&' + q; csv.href = '/api/v1/catalogs/export?format=csv&' + q;
      open.classList.toggle('off', !sel.length); open.style.pointerEvents = sel.length ? '' : 'none';
    };
    const all = v => { picks.forEach(p => { p.x.checked = v; }); link(); };
    for (const e of [who, cols, dividers, breaks, standard, dates, ...picks.map(p => p.x)]) if (e) e.addEventListener('change', link);
    link();
    modal({ title: t('cat.export'), wide: true, body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('cat.exportHelp2')),
      h('div', { class: 'grid g2' }, who ? h('label', { class: 'f' }, t('cat.forWho'), who) : null, h('label', { class: 'f' }, t('cat.grid'), cols)), own,
      h('label', { class: 'check' }, dividers, t('cat.dividers')), h('label', { class: 'check' }, breaks, t('cat.breaks')), stdRow, dateRow,
      h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, t('cat.sections')), h('div', { class: 'row' }, btn(t('common.all'), { small: true, onclick: () => all(true) }), btn(t('cat.none'), { small: true, onclick: () => all(false) }))),
      h('div', { class: 'catpick' }, picks.map(p => h('label', { class: 'check' }, p.x, (CAT_EMOJI[p.slug] || '') + ' ' + p.name))),
      h('div', { class: 'row' }, open, csv, isAdmin ? btn(t('cov.edit'), { icon: 'edit', onclick: () => { ctx.nav('covers'); } }) : null)) });
  }

  const search = h('input', { type: 'search', placeholder: t('cat.search'), oninput: debounce(e => { st.q = e.target.value; draw(); }, 120) });
  const viewAs = staff ? h('select', { 'aria-label': t('cat.viewAdmin'), onchange: e => { asId = e.target.value; load(); } },
    h('option', { value: '' }, isAdmin ? t('cat.viewAdmin') : t('cat.viewMine')),
    customers.map(c => h('option', { value: c.id, selected: String(c.id) === asId }, t('cat.viewAs', { name: customerLabel({ customer_business: c.business_name, customer_name: c.name }) })))) : null;

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } }, search), viewAs ? h('div', { style: { minWidth: '220px' } }, viewAs) : null,
      isAdmin ? h('label', { class: 'check small' }, h('input', { type: 'checkbox', onchange: e => { st.inactive = e.target.checked; draw(); } }), t('cat.showInactive')) : null,
      btn(t('scan.open'), { icon: 'scan', onclick: scan }), btn(t('cat.export'), { icon: 'download', onclick: exportMenu }),
      isAdmin ? btn(t('cat.newProduct'), { kind: 'primary', icon: 'plus', onclick: () => editProduct(null) }) : null),
    chipsBox, info, grid), goCart);
  fab();
  await load();
  if (params.query.get('export') === '1') exportMenu();
}
