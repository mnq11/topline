// Divider pages of the catalogue: words, colour and picture for each category. Administrator only.
import { t, getLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { shrink } from '../ocr.js';
import { h, btn, svg, toast, modal, pill, confirmBox, clear, empty } from '../ui.js';

export default async function (view, params, ctx) {
  ctx.setTitle(t('cov.title'));
  const box = h('div', { class: 'covers' });
  const pics = new Map();
  (await api.get('/products')).forEach(p => { const l = pics.get(p.category) || []; if (l.length < 3) l.push(p.sku); pics.set(p.category, l); });

  const look = (c, img) => h('div', { class: 'cover-mini', style: { background: c.color } },
    c.layout === 'photo' && img ? h('div', { class: 'ph', style: { backgroundImage: `url("${img}")` } }) : h('div', { class: 'cut' }, (pics.get(c.slug) || []).map(s => h('img', { src: `/media/cutouts/${s}.webp`, alt: '', loading: 'lazy', onerror: e => e.target.remove() }))),
    h('div', { class: 'tx' }, h('b', { dir: 'rtl' }, c.title_ar), h('span', { dir: 'ltr' }, c.title_en), h('small', { dir: 'rtl' }, c.tagline_ar)));

  async function load() {
    const items = (await api.get('/catalogs/covers')).items;
    clear(box).append(...items.map(c => h('button', { class: 'covercard', type: 'button', onclick: () => edit(c) }, look(c, c.image_url), h('div', { class: 'row between' }, h('b', {}, getLang() === 'ar' ? c.name_ar || c.name_en : c.name_en), c.custom ? pill(t('cov.custom'), 'info') : null))));
  }

  function edit(c) {
    const f = { title_ar: h('input', { value: c.title_ar, dir: 'rtl', maxLength: 60 }), title_en: h('input', { value: c.title_en, dir: 'ltr', maxLength: 60 }), tagline_ar: h('input', { value: c.tagline_ar, dir: 'rtl', maxLength: 120 }),
      tagline_en: h('input', { value: c.tagline_en, dir: 'ltr', maxLength: 120 }), color: h('input', { type: 'color', value: c.color }), layout: h('select', {}, h('option', { value: 'products' }, t('cov.l_products')), h('option', { value: 'photo' }, t('cov.l_photo'))) };
    f.layout.value = c.layout;
    let img = c.image_url, file = null, removed = false;
    const pick = h('input', { type: 'file', accept: 'image/*', hidden: true, 'aria-label': t('cov.photo'), onchange: async e => {
      const x = e.target.files[0]; e.target.value = ''; if (!x) return;
      try { file = (await shrink(x)).url; img = file; removed = false; f.layout.value = 'photo'; draw(); } catch (err) { toast(t('err.bad_file'), 'bad'); }
    } });
    const prev = h('div', { class: 'coverprev' }), rm = btn(t('cov.removePhoto'), { small: true, onclick: () => { img = file = null; removed = true; f.layout.value = 'products'; draw(); } });
    const vals = () => Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]));
    const draw = () => { clear(prev).append(look(Object.assign({}, c, vals()), img)); rm.hidden = !img; };
    Object.values(f).forEach(el => el.addEventListener('input', draw)); draw();
    const lab = (k, el) => h('label', { class: 'f' }, k, el);
    modal({ title: t('cov.title') + ' — ' + (getLang() === 'ar' ? c.name_ar || c.name_en : c.name_en), wide: true, body: h('div', { class: 'coveredit' }, prev, h('div', { class: 'stack' },
      h('div', { class: 'grid g2' }, lab(t('cov.titleAr'), f.title_ar), lab(t('cov.titleEn'), f.title_en), lab(t('cov.tagAr'), f.tagline_ar), lab(t('cov.tagEn'), f.tagline_en), lab(t('cov.color'), f.color), lab(t('cov.layout'), f.layout)),
      h('div', { class: 'row' }, btn(t('cov.photo'), { icon: 'upload', onclick: () => pick.click() }), rm, pick), h('div', { class: 'muted small' }, t('cov.photoHint')))),
      footer: close => [c.custom ? btn(t('cov.reset'), { onclick: async () => { if (!await confirmBox(t('cov.resetAsk'))) return; try { await api.del('/catalogs/covers/' + c.slug); close(); load(); } catch (e) { toast(errMsg(e), 'bad'); } } }) : null,
        btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
          if (f.layout.value === 'photo' && !img) return toast(t('cov.needPhoto'), 'warn');
          try { await api.put('/catalogs/covers/' + c.slug, Object.assign(vals(), { file: file ? { data: file } : null, remove_image: removed })); toast(t('common.saved'), 'ok'); close(); load(); } catch (e) { toast(errMsg(e), 'bad'); }
        } })].filter(Boolean) });
  }
  view.append(h('div', { class: 'stack' }, h('div', { class: 'row between' }, h('div', { class: 'muted' }, t('cov.help')), h('div', { class: 'row' }, btn(t('common.back'), { onclick: () => ctx.nav('catalog') }), h('a', { class: 'btn primary', target: '_blank', href: '/api/v1/catalogs/export?format=html' }, svg('catalog'), t('cat.openCatalogue')))), box));
  await load();
}
