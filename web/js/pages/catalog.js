import { t, getLang } from '../i18n.js';
import { stepper } from '../stepper.js';
import { cartLines, saveCart, setQty, qtyOf } from '../cart.js';
import { scanProducts } from '../scanner.js';
import { bigPicture } from '../zoompic.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, money, poundsToPence, penceToPounds, badge, pill, toast, modal, debounce, empty, CAT_EMOJI, catName, customerLabel, spinner, clear, table } from '../ui.js';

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
  const grid = h('div', { class: 'products' });
  const chipsBox = h('div', { class: 'chips' });
  const info = h('div', { class: 'muted small' });
  const rawMode = () => isAdmin && !asId;

  async function load() {
    clear(grid).append(spinner());
    if (rawMode()) {
      const rows = await api.get('/admin/products');
      products = rows.map(r => Object.assign(r, { category: r.category_slug, unit_price_p: r.base_price_p, tiers: [],
        available: (r.on_hand || 0) - (r.reserved || 0), availability: availability((r.on_hand || 0) - (r.reserved || 0)) }));
    } else {
      products = await api.get('/products' + (asId ? '?for_account_id=' + asId : ''));
    }
    draw();
  }

  function draw() {
    const q = st.q.trim().toLowerCase();
    const list = products.filter(p => (st.inactive || p.active !== 0) && (st.cat === 'all' || p.category === st.cat) &&
      (!q || p.name.toLowerCase().includes(q) || p.sku.toLowerCase().includes(q)));
    const cats = new Map();
    products.filter(p => st.inactive || p.active !== 0).forEach(p => { const c = cats.get(p.category) || { n: 0, p }; c.n++; cats.set(p.category, c); });
    clear(chipsBox).append(h('button', { class: 'chip ' + (st.cat === 'all' ? 'on' : ''), onclick: () => { st.cat = 'all'; draw(); } }, t('common.all'), h('span', { class: 'n' }, products.length)),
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
      tiers.length ? h('div', { class: 'tiers' }, tiers) : null,
      h('div', {}, badge('avail', p.availability))) });
  }

  function card(p) {
    const showAvail = staff && p.available !== undefined;
    const tiers = (p.tiers || []).map(x => h('span', { class: 'tier' }, `${x.min_qty}+ → ${money(x.unit_price_p)}`));
    return h('div', { class: 'prod' + (p.active === 0 ? ' off' : '') },
      productImage(p, () => quickView(p)),
      h('div', { class: 'body' },
        h('div', { class: 'name' }, p.name), h('div', { class: 'pack' }, p.pack_desc || (p.units_per_carton ? p.units_per_carton + ' pcs' : '')),
        h('div', { class: 'price' }, money(p.unit_price_p), ' ', h('small', {}, '/ ' + t('unit.' + p.sale_unit))),
        p.price_source && p.price_source !== 'base' ? h('div', {}, pill(p.price_label || t('cat.special'), 'info')) : null,
        tiers.length ? h('div', { class: 'tiers' }, tiers) : null,
        p.rule_count ? h('div', { class: 'muted tiny' }, t('cat.rules', { n: p.rule_count })) : null,
        h('div', { class: 'foot' }, badge('avail', p.availability), showAvail ? h('span', { class: 'muted small num' }, t('cat.available', { n: p.available })) : null),
        p.active !== 0 ? stepper(p, (n, before) => inCart(p, n, before)) : null,
        staff ? h('div', { class: 'row' },
          rawMode() ? btn(t('common.edit'), { small: true, icon: 'edit', onclick: () => editProduct(p) }) : null,
          role === 'distributor' ? btn(t('common.edit'), { small: true, icon: 'edit', onclick: () => distributorEdit(p) }) : null,
          p.active === 0 ? pill(t('cat.inactive'), 'bad') : null) : null));
  }

  const goCart = h('button', { class: 'btn primary cartfab', type: 'button', onclick: () => ctx.nav('cart') });
  function fab() { const n = cartLines(); goCart.hidden = !n; goCart.replaceChildren(svg('cart'), t('cart.view', { n })); }
  function inCart(p, n, before) {
    if (n && asId && String(S.cart.customerId) !== String(asId) && (!S.cart.customerId || cartLines() === 1)) { S.cart.customerId = asId; saveCart(); }
    if (n && !before) toast(t('cat.added', { name: p.name, n: cartLines() }), 'ok');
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
      h('h3', {}, t('dp.details')), h('div', { class: 'grid g2' }, lab('name', t('inv.product'), h('input', { value: pr.name, dir: 'ltr' })), lab('name_ar', t('dp.nameAr'), h('input', { value: v(pr.name_ar), dir: 'rtl' })),
        lab('pack_desc', t('cat.pack'), h('input', { value: v(pr.pack_desc), dir: 'ltr' })), lab('units_per_carton', t('cat.unitsPerCarton'), h('input', { type: 'number', min: 1, value: v(pr.units_per_carton), dir: 'ltr' })),
        lab('min_order_qty', t('cat.minOrder'), h('input', { type: 'number', min: 1, value: pr.min_order_qty, dir: 'ltr' }))), h('div', { class: 'muted small' }, t('dp.detailsHelp'))),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const prices = rows.map(r => ({ account_id: r.c.id, unit_price_p: r.el.value.trim() ? poundsToPence(r.el.value) : null }));
        if (prices.some(x => Number.isNaN(x.unit_price_p))) return toast(t('err.invalid_price'), 'bad');
        try { await api.put(`/products/${p.id}/customer-prices`, { prices }); await api.patch('/products/' + p.id, Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]))); toast(t('common.saved'), 'ok'); close(); load(); }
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
      field('sale_unit', t('cat.saleUnit'), h('select', {}, ['carton', 'sack', 'box'].map(u => h('option', { value: u, selected: (p ? p.sale_unit : 'carton') === u }, t('unit.' + u))))),
      field('units_per_carton', t('cat.unitsPerCarton'), h('input', { type: 'number', min: 1, value: v(p && p.units_per_carton), dir: 'ltr' })),
      field('vat_rate', t('cat.vat'), h('input', { type: 'number', min: 0, max: 100, value: v(p ? p.vat_rate : 0), dir: 'ltr' })),
      field('min_order_qty', t('cat.minOrder'), h('input', { type: 'number', min: 1, value: v(p ? p.min_order_qty : 1), dir: 'ltr' })),
      field('notes', t('cat.notes'), h('input', { value: v(p && p.notes) })));
    f.active = h('input', { type: 'checkbox', checked: p ? p.active !== 0 : true });
    body.append(basic, h('label', { class: 'check' }, f.active, t('cat.activeLabel')));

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
            units_per_carton: f.units_per_carton.value, vat_rate: f.vat_rate.value, min_order_qty: f.min_order_qty.value, notes: f.notes.value, active: f.active.checked ? 1 : 0, image: p && p.image };
          if (!(data.base_price_p >= 0)) throw Object.assign(new Error('x'), { status: 400, code: 'invalid_price' });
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

  function exportMenu() {
    const q = asId ? '&for_account_id=' + asId : '';
    const cols = h('select', {}, h('option', { value: 3 }, t('cat.grid3')), h('option', { value: 4 }, t('cat.grid4'))), breaks = h('input', { type: 'checkbox', checked: true });
    const pdf = h('a', { class: 'btn primary', target: '_blank' }, svg('print'), t('cat.exportPdf'));
    const link = () => { pdf.href = `/api/v1/catalogs/export?format=html&cols=${cols.value}&breaks=${breaks.checked ? 1 : 0}${q}`; };
    cols.addEventListener('change', link); breaks.addEventListener('change', link); link();
    modal({
      title: t('cat.export'),
      body: h('div', { class: 'stack' }, h('div', { class: 'muted' }, t('cat.exportHelp')),
        h('label', { class: 'f' }, t('cat.grid'), cols), h('label', { class: 'check' }, breaks, t('cat.breaks')), pdf,
        h('a', { class: 'btn', href: '/api/v1/catalogs/export?format=csv' + q }, svg('download'), t('cat.exportCsv'))),
    });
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
}
