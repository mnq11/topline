// Offers: products at a special price for some days, their own catalogue, and sending it to customers.
import { t, getLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, money, poundsToPence, penceToPounds, pill, table, toast, modal, fmtDate, fmtDateTime, empty, clear, prodCell, pstack, confirmBox, debounce, badge } from '../ui.js';
import { stepper } from '../stepper.js';

const TONE = { draft: '', scheduled: 'info', active: 'ok', ended: 'bad' };
const cataLink = o => h('a', { class: 'btn', target: '_blank', href: `/api/v1/offers/${o.id}/catalogue` }, svg('print'), t('of.catalogue'));
async function copy(text) { try { await navigator.clipboard.writeText(text); toast(t('of.copied'), 'ok'); } catch (e) { modal({ title: t('of.copy'), body: h('textarea', { rows: 8, readonly: true }, text) }); } }

export default async function (view, params, ctx) {
  const role = ctx.S.user.role, seller = role !== 'customer';
  if (params.id === 'new') return edit(view, null, ctx);
  if (params.id && params.parts[2] === 'edit') return edit(view, await api.get('/offers/' + params.id), ctx);
  if (params.id) return detail(view, params.id, ctx, seller);
  ctx.setTitle(t('nav.offers'));
  const list = (await api.get('/offers')).items;
  if (!seller && list.length === 1) return detail(view, list[0].id, ctx, false);
  view.append(h('div', { class: 'stack' }, seller ? h('div', { class: 'row between' }, h('div', { class: 'muted' }, t(role === 'admin' ? 'of.helpAdmin' : 'of.helpDist')), h('div', { class: 'row' }, btn(t('of.fullCatalogue'), { icon: 'catalog', onclick: () => ctx.nav('catalog?export=1') }), btn(t('of.new'), { kind: 'primary', icon: 'plus', onclick: () => ctx.nav('offers/new') }))) : null,
    list.length ? h('div', { class: 'offers' }, list.map(o => h('a', { class: 'card stack', href: '#/offers/' + o.id, style: { color: 'inherit' } },
      h('div', { class: 'row between' }, h('b', { dir: 'auto', style: { fontSize: '17px' } }, o.title), pill(t('of.s_' + o.state), TONE[o.state])), pstack(o.thumb_skus, o.n_items, 6),
      h('div', { class: 'muted small' }, `${fmtDate(o.valid_from)} – ${fmtDate(o.valid_to)}`, seller ? ' · ' + (o.owner_role === 'admin' ? t('of.company') : o.owner_name) : '', seller && o.n_sent ? ' · ' + t('of.sentN', { n: o.n_sent }) : '')))) : h('div', { class: 'card' }, empty('🏷️', t('of.none')))));
}

async function detail(view, id, ctx, seller) {
  const o = await api.get('/offers/' + id), dist = ctx.S.user.role === 'distributor';
  ctx.setTitle(t('nav.offers'));
  const status = async s => { try { await api.post(`/offers/${o.id}/status`, { status: s }); toast(t('common.saved'), 'ok'); ctx.reload(); } catch (e) { toast(errMsg(e), 'bad'); } };
  const products = seller ? [] : await api.get('/products');
  view.append(h('div', { class: 'stack' },
    h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav('offers') }), cataLink(o),
      seller && o.state === 'active' ? btn(t('of.send'), { kind: 'primary', icon: 'outbox', onclick: () => sendBox(o, ctx) }) : null,
      seller && o.mine ? btn(t('common.edit'), { icon: 'edit', onclick: () => ctx.nav(`offers/${o.id}/edit`) }) : null,
      seller && o.mine && o.status !== 'active' ? btn(t('of.publish'), { kind: 'primary', icon: 'check', onclick: () => status('active') }) : null,
      seller && o.mine && o.status === 'active' ? btn(t('of.end'), { onclick: async () => { if (await confirmBox(t('of.endAsk'), { danger: true })) status('ended'); } }) : null,
      seller && o.mine && o.status === 'draft' ? btn(t('common.delete'), { icon: 'trash', onclick: async () => { if (await confirmBox(t('of.deleteAsk'), { danger: true })) { await api.del('/offers/' + o.id); ctx.nav('offers'); } } }) : null),
    h('div', { class: 'card stack' }, h('div', { class: 'row between' }, h('h2', { dir: 'auto' }, o.title), pill(t('of.s_' + o.state), TONE[o.state])), o.note ? h('div', { dir: 'auto', style: { whiteSpace: 'pre-line' } }, o.note) : null, h('div', { class: 'muted' }, `${fmtDate(o.valid_from)} – ${fmtDate(o.valid_to)}`)),
    o.items.length ? h('div', { class: 'products' }, o.items.map(i => {
      const p = products.find(x => x.id === i.product_id);
      return h('div', { class: 'prod' }, h('div', { class: 'img' }, i.image ? h('img', { src: i.image, alt: '', loading: 'lazy' }) : '📦', i.off_pct ? h('span', { class: 'flag', dir: 'ltr' }, pill(`-${i.off_pct}%`, 'bad')) : null),
        h('div', { class: 'body' }, h('div', { class: 'name' }, i.name), h('div', { class: 'price' }, money(i.price_p), ' ', i.off_pct ? h('small', {}, h('s', {}, money(i.normal_p))) : null), i.min_qty > 1 ? h('div', { class: 'muted small' }, t('of.from', { n: i.min_qty })) : null,
          dist && i.own_p != null ? h('div', { class: 'muted small' }, t('of.yourProfit') + ': ' + money(Math.max(i.price_p - i.own_p, 0))) : null,
          p ? h('div', { class: 'foot' }, badge('avail', p.availability)) : null, p && o.state === 'active' ? stepper(p, (n, before) => { if (n && !before) toast(t('cart.added', { name: p.name, n }), 'ok', { label: t('cart.open'), onclick: () => ctx.nav('cart') }); }, { addButton: true }) : null));
    })) : h('div', { class: 'card' }, empty('🏷️', t('of.noItems')))));
}

async function edit(view, o, ctx) {
  ctx.setTitle(t(o ? 'of.edit' : 'of.new'));
  const dist = ctx.S.user.role === 'distributor';
  const products = await api.get('/products'), base = dist ? null : new Map((await api.get('/admin/products')).map(p => [p.id, p.base_price_p]));
  const day = n => new Date(Date.now() + n * 864e5).toISOString().slice(0, 10);
  const title = h('input', { value: o ? o.title : '', maxLength: 100, dir: 'auto' }), note = h('textarea', { rows: 2, maxLength: 500, dir: 'auto' }, o && o.note || ''), from = h('input', { type: 'date', dir: 'ltr', value: o ? o.valid_from : day(0) }), to = h('input', { type: 'date', dir: 'ltr', value: o ? o.valid_to : day(14) });
  const items = new Map((o ? o.items : []).map(i => [i.product_id, { sku: i.sku, name: i.name, normal: i.base_price_p, own: i.own_p, price: penceToPounds(i.price_p), min: i.min_qty }]));
  const box = h('div', {}), hits = h('div', { class: 'stack', style: { gap: '6px' } }), pctIn = h('input', { type: 'number', min: 1, max: 90, dir: 'ltr', placeholder: '10', 'aria-label': t('of.percent') });
  const search = h('input', { type: 'search', placeholder: t('of.addPh'), oninput: debounce(() => find(), 150) });
  const cat = h('select', { onchange: () => find() }, h('option', { value: '' }, t('of.allCats')), [...new Map(products.map(p => [p.category, getLang() === 'ar' ? p.category_ar || p.category_en : p.category_en]))].map(([v, l]) => h('option', { value: v }, l)));
  const normal = p => base ? base.get(p.id) || p.unit_price_p : null;
  const add = p => { if (!items.has(p.id)) items.set(p.id, { sku: p.sku, name: p.name, normal: normal(p), own: dist ? p.unit_price_p : null, price: '', min: 1 }); draw(); find(); };
  function find() {
    const q = search.value.trim().toLowerCase();
    if (!q && !cat.value) return clear(hits);
    const list = products.filter(p => !items.has(p.id) && (!cat.value || p.category === cat.value) && (!q || (p.name + ' ' + p.sku).toLowerCase().includes(q)));
    clear(hits).append(...list.slice(0, 8).map(p => h('div', { class: 'row between' }, prodCell(p.sku, p.name, p.sku), btn(t('scan.add'), { small: true, icon: 'plus', onclick: () => add(p) }))),
      list.length > 1 && cat.value ? btn(t('of.addAll', { n: list.length }), { small: true, onclick: () => { list.forEach(p => { if (!items.has(p.id)) items.set(p.id, { sku: p.sku, name: p.name, normal: normal(p), own: dist ? p.unit_price_p : null, price: '', min: 1 }); }); draw(); find(); } }) : '');
  }
  function draw() {
    clear(box).append(items.size ? table([
      { label: t('inv.product'), render: ([, i]) => prodCell(i.sku, i.name, i.sku) },
      { label: t(dist ? 'of.ownPrice' : 'of.normal'), render: ([, i]) => { const v = dist ? i.own : i.normal; return v != null ? money(v) : '—'; }, align: 'end' },
      { label: t('of.price') + ' £', render: ([, i]) => h('input', { inputmode: 'decimal', dir: 'ltr', value: i.price, 'aria-label': t('of.price') + ' — ' + i.name, style: { width: '96px' }, oninput: e => { i.price = e.target.value; } }), align: 'end' },
      { label: t('rule.minQty'), render: ([, i]) => h('input', { type: 'number', min: 1, dir: 'ltr', value: i.min, 'aria-label': t('rule.minQty') + ' — ' + i.name, style: { width: '76px' }, oninput: e => { i.min = e.target.value; } }), align: 'end' },
      { label: '', render: ([id, i]) => h('button', { class: 'iconbtn', type: 'button', 'aria-label': t('common.delete') + ' — ' + i.name, onclick: () => { items.delete(id); draw(); find(); } }, svg('trash')) }], [...items]) : empty('🏷️', t('of.noItems')));
  }
  const save = async publish => {
    const list = [...items].map(([id, i]) => ({ product_id: id, price_p: poundsToPence(i.price), min_qty: +i.min || 1 }));
    if (list.some(i => !(i.price_p > 0))) return toast(t('err.invalid_price'), 'bad');
    const data = { title: title.value, note: note.value, valid_from: from.value, valid_to: to.value, items: list };
    try { const r = o ? await api.put('/offers/' + o.id, data) : await api.post('/offers', data); o = r; if (publish) await api.post(`/offers/${r.id}/status`, { status: 'active' }); toast(t('common.saved'), 'ok'); ctx.nav('offers/' + r.id); }
    catch (e) { toast(errMsg(e), 'bad'); }
  };
  view.append(h('div', { class: 'stack' },
    h('div', { class: 'card grid g2' }, h('label', { class: 'f' }, t('of.title'), title), h('label', { class: 'f' }, t('of.note'), note), h('label', { class: 'f' }, t('rule.from'), from), h('label', { class: 'f' }, t('rule.to'), to)),
    h('div', { class: 'card stack' }, h('h2', {}, t('of.products')), h('div', { class: 'grid g2' }, search, cat), hits,
      dist ? h('div', { class: 'notice' }, t('of.distFloor')) : [h('div', { class: 'notice' }, t('of.adminNote')), h('div', { class: 'row' }, h('span', {}, t('of.percent')), h('div', { style: { width: '90px' } }, pctIn), btn(t('dp.fill'), { small: true, onclick: () => { const v = +pctIn.value; if (!(v > 0 && v < 100)) return; items.forEach(i => { if (i.normal) i.price = penceToPounds(Math.max(1, Math.round(i.normal * (100 - v) / 100))); }); draw(); } }))], box),
    h('div', { class: 'row' }, btn(t('common.cancel'), { onclick: () => ctx.nav(o ? 'offers/' + o.id : 'offers') }), o && o.status === 'active' ? null : btn(t('of.saveDraft'), { onclick: () => save(false) }), btn(t(o && o.status === 'active' ? 'common.save' : 'of.savePublish'), { kind: 'primary', icon: 'check', onclick: () => save(true) }))));
  draw();
}

async function sendBox(o, ctx) {
  const d = await api.get(`/offers/${o.id}/audience`), pick = new Set(), body = h('div', { class: 'stack' });
  const mark = async (c, channel) => { try { await api.post(`/offers/${o.id}/send`, { channel, customer_ids: [c.id], manual: true }); c.sent[channel] = new Date().toISOString(); draw(); } catch (e) { toast(errMsg(e), 'bad'); } };
  const auto = async channel => { try { const r = await api.post(`/offers/${o.id}/send`, { channel, customer_ids: [...pick] }); toast(t('of.queued', { n: r.queued }) + (r.skipped.length ? ' · ' + t('of.skipped', { list: r.skipped.join('، ') }) : ''), r.queued ? 'ok' : 'warn'); Object.assign(d, await api.get(`/offers/${o.id}/audience`)); draw(); } catch (e) { toast(errMsg(e), 'bad'); } };
  const one = (c, channel, href) => !href || c.opted_out ? null : h('a', { class: 'btn sm', href, target: '_blank', rel: 'noopener', 'aria-label': t('ob.ch_' + channel) + ' — ' + c.name, onclick: () => mark(c, channel) }, svg(channel === 'email' ? 'outbox' : 'whatsapp'), t('ob.ch_' + channel), c.sent[channel] ? ' ✓' : '');
  function draw() {
    const any = d.email_configured || d.whatsapp_configured;
    clear(body).append(
      h('div', { class: 'row' }, navigator.share ? btn(t('of.share'), { kind: 'primary', icon: 'link', onclick: () => navigator.share({ title: o.title, text: d.text }).catch(() => {}) }) : null, btn(t('of.copyLink'), { icon: 'link', onclick: () => copy(d.link) }), btn(t('of.copyText'), { onclick: () => copy(d.text) }), cataLink(o)),
      h('div', { class: 'muted small' }, t('of.sendHelp')),
      any ? h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: pick.size > 0, onchange: e => { pick.clear(); if (e.target.checked) d.customers.filter(c => !c.opted_out).forEach(c => pick.add(c.id)); draw(); } }), t('common.all')),
        d.email_configured ? btn(t('of.autoEmail', { n: pick.size }), { small: true, kind: 'primary', disabled: !pick.size, onclick: () => auto('email') }) : null, d.whatsapp_configured ? btn(t('of.autoWa', { n: pick.size }), { small: true, kind: 'primary', disabled: !pick.size, onclick: () => auto('whatsapp') }) : null) : h('div', { class: 'notice' }, t('of.manualOnly')),
      d.customers.length ? h('div', { class: 'stack', style: { gap: '8px' } }, d.customers.map(c => h('div', { class: 'row between sendrow' }, h('label', { class: 'check' }, any ? h('input', { type: 'checkbox', checked: pick.has(c.id), disabled: c.opted_out, onchange: e => { if (e.target.checked) pick.add(c.id); else pick.delete(c.id); draw(); } }) : null,
        h('span', {}, h('b', {}, c.name), h('div', { class: 'muted tiny', dir: 'ltr' }, [c.email, c.whatsapp].filter(Boolean).join(' · ')))), c.opted_out ? pill(t('of.optedOut'), 'warn') : h('div', { class: 'row', style: { gap: '6px' } }, one(c, 'whatsapp', c.wa_link), one(c, 'email', c.mail_link))))) : empty('👥', t('ord.noCustomers')));
  }
  draw();
  modal({ title: t('of.send') + ' — ' + o.title, wide: true, body });
}
