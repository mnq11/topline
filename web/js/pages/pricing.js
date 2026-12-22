// Prices & import: download the Excel sheet, fill it in, upload, review every change, apply.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, money, table, toast, confirmBox, empty, clear, spinner, prodCell } from '../ui.js';

const FIELD_LABEL = { price: 'pr.f_price', dist: 'pr.f_dist', tiers: 'pr.f_tiers', cost: 'pr.f_cost', upc: 'pr.f_upc', pallet: 'pr.f_pallet',
  moq: 'pr.f_moq', active: 'pr.f_active', vat: 'pr.f_vat', minlvl: 'pr.f_minlvl', confirmed: 'pr.f_confirmed' };
const MONEY_FIELDS = new Set(['price', 'dist', 'cost']);

function fmtVal(key, v) {
  if (v == null) return t('pr.none');
  if (key === 'tiers') return v.length ? v.map(([q, p]) => `${q}+ → ${money(p)}`).join(' · ') : t('pr.none');
  if (MONEY_FIELDS.has(key)) return money(v);
  if (key === 'vat') return v + '%';
  if (key === 'active') return v ? '✓' : '✗';
  if (key === 'confirmed') return v ? '✓' : '✗';
  return String(v);
}

function toBase64(buf) {
  const bytes = new Uint8Array(buf);
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.pricing'));
  const dash = await api.get('/dashboard');
  const result = h('div', { class: 'stack' });
  const file = h('input', { type: 'file', accept: '.xlsx,.csv', hidden: true });
  let current = null, changedN = 0;                  // current = {filename, data}

  const dl = (blank) => h('a', { class: 'btn', href: '/api/v1/admin/pricing/template?blank=' + (blank ? 1 : 0), download: '' }, svg('download'), blank ? t('pr.dlBlank') : t('pr.dlCurrent'));
  const pending = dash.unconfirmed_prices || 0;

  async function onFile() {
    const f = file.files[0];
    file.value = '';
    if (!f) return;
    clear(result).append(h('div', { class: 'muted row' }, spinner(), t('pr.reading')));
    try {
      current = { filename: f.name, data: toBase64(await f.arrayBuffer()) };
      const r = await api.post('/admin/pricing/preview', current);
      drawPreview(r);
    } catch (e) { clear(result).append(h('div', { class: 'notice bad' }, errMsg(e))); current = null; }
  }
  file.addEventListener('change', onFile);

  function drawPreview(r) {
    changedN = r.changed;
    const tile = (k, v, tone = '') => h('div', { class: 'tile ' + tone }, h('div', { class: 'k' }, k), h('div', { class: 'v num' }, v));
    const out = [h('div', { class: 'grid g4' },
      tile(t('pr.rows'), r.rows), tile(t('pr.willChange'), r.changed, r.changed ? 'ok' : ''), tile(t('pr.unchanged'), r.unchanged),
      tile(t('pr.errors'), r.errors.length, r.errors.length ? 'bad' : ''))];
    if (r.warnings.length) out[0].append(tile(t('pr.warnings'), r.warnings.length, 'warn'));

    if (r.errors.length) {
      out.push(h('div', { class: 'notice bad' }, t('pr.fix')),
        h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 0' } }, h('h2', {}, t('pr.errors'))),
          table([{ label: '#', render: e => e.row, align: 'end' }, { label: 'SKU', render: e => e.sku ? prodCell(e.sku, e.sku, null, { size: 'sm', bold: false }) : '—' },
            { label: t('pr.problem'), render: e => e.message }], r.errors)));
    }
    if (r.warnings.length) {
      out.push(h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 0' } }, h('h2', {}, t('pr.warnings'))),
        table([{ label: '#', render: e => e.row, align: 'end' }, { label: 'SKU', render: e => prodCell(e.sku, e.sku, null, { size: 'sm', bold: false }) },
          { label: t('pr.problem'), render: e => e.message }], r.warnings)));
    }
    if (r.changes.length) {
      out.push(h('div', { class: 'card flush' }, h('div', { style: { padding: '16px 18px 0' } }, h('h2', {}, t('pr.changes'))),
        table([{ label: '#', render: c => c.row, align: 'end' }, { label: 'SKU', render: c => prodCell(c.sku, c.sku, null, { size: 'sm', bold: false }) },
          { label: t('pr.product'), render: c => h('span', { dir: 'ltr' }, c.name) },
          { label: t('pr.changes'), render: c => h('div', { class: 'stack', style: { gap: '2px' } }, Object.entries(c.diff).map(([k, [a, b]]) =>
            h('div', { class: 'small' }, h('span', { class: 'muted' }, t(FIELD_LABEL[k] || k), ': '), h('span', { dir: 'ltr' }, fmtVal(k, a), ' → ', h('b', {}, fmtVal(k, b)))))) },
        ], r.changes)));
    } else if (!r.errors.length) out.push(h('div', { class: 'card' }, empty('✓', t('pr.noChanges'))));

    if (r.changed && !r.errors.length) {
      out.push(h('div', {}, btn(t('pr.apply', { n: r.changed }), { kind: 'primary', icon: 'check', onclick: apply })));
    }
    clear(result).append(...out);
  }

  async function apply() {
    if (!current) return;
    if (!await confirmBox(t('pr.apply', { n: changedN }), { okLabel: t('common.confirm') })) return;
    try {
      const r = await api.post('/admin/pricing/import', current);
      toast(t('pr.applied', { n: r.applied }), 'ok'); current = null;
      ctx.reload();
    } catch (e) { toast(errMsg(e), 'bad'); }
  }

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'muted' }, t('pr.intro')),
    h('div', { class: 'notice ' + (pending ? 'warn' : 'ok') }, pending ? t('pr.unconfirmed', { n: pending }) : t('pr.allConfirmed')),
    h('div', { class: 'grid g2' },
      h('div', { class: 'card stack' }, h('h2', {}, t('pr.step1')), h('div', { class: 'muted' }, t('pr.step1Help')),
        h('div', { class: 'row' }, dl(true), dl(false)), h('div', { class: 'muted small' }, t('pr.legend'))),
      h('div', { class: 'card stack' }, h('h2', {}, t('pr.step2')), h('div', { class: 'muted' }, t('pr.step2Help')),
        h('div', {}, file, btn(t('pr.choose'), { kind: 'primary', icon: 'plus', onclick: () => file.click() })))),
    result));
}
