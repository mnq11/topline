// Repacking and light production: recipes (bill of materials), production orders, yield and cost report.
import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, pill, table, toast, modal, confirmBox, fmtDate, fmtDateTime, empty, clear, spinner, money, svg, prodCell, withPreview } from '../ui.js';
import { formModal } from '../forms.js';

const TABS = ['orders', 'recipes', 'report'];
const ST_TONE = { planned: 'warn', done: 'ok', cancelled: '' };
const tile = (k, v, tone) => h('div', { class: 'tile ' + (tone || '') }, h('div', { class: 'k' }, k), h('div', { class: 'v num', style: { fontSize: '1.15rem' } }, v));

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.production'));
  const role = ctx.S.user.role, canWork = ['admin', 'warehouse'].includes(role);
  const st = { tab: TABS.includes(params.parts[1]) ? params.parts[1] : 'orders', status: 'planned', days: 30 };
  const tabs = h('div', { class: 'tabs' }), body = h('div', {});
  view.append(h('div', { class: 'stack' }, tabs, body));
  let products = [];

  async function draw() {
    clear(tabs).append(...TABS.map(k => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, t('pr.tab_' + k))));
    clear(body).append(spinner());
    try { await ({ orders, recipes, report })[st.tab](); } catch (e) { clear(body).append(h('div', { class: 'notice bad' }, errMsg(e))); }
  }
  const loadProducts = async () => { if (!products.length) products = await api.get('/inventory'); return products; };
  const closeModals = () => document.querySelectorAll('.modal-bg').forEach(m => m.remove());

  // ------------------------------------------------------------ orders
  async function orders() {
    const list = (await api.get('/production/orders' + (st.status ? '?status=' + st.status : ''))).items;
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
        h('div', { class: 'chips' }, ['planned', 'done', 'cancelled', ''].map(s => h('button', { class: 'chip ' + (st.status === s ? 'on' : ''), onclick: () => { st.status = s; draw(); } }, s ? t('pr.st_' + s) : t('wo.f_all')))),
        canWork ? btn(t('pr.newOrder'), { kind: 'primary', icon: 'plus', onclick: newOrder }) : null),
      list.length ? h('div', { class: 'card flush' }, table([
        { label: t('ord.code'), render: o => h('b', {}, o.code) },
        { label: t('pr.recipe'), render: o => h('div', {}, o.bom_name, h('div', { class: 'muted small' }, o.output_name)) },
        { label: t('pr.runs'), render: o => o.runs, align: 'end', cls: 'num' },
        { label: t('pr.output'), render: o => (o.output_qty != null ? o.output_qty : o.expected_qty || o.per_run * o.runs), align: 'end', cls: 'num' },
        { label: t('pr.unitCost'), render: o => o.unit_cost_p != null ? money(o.unit_cost_p) : '—', align: 'end', cls: 'num' },
        { label: t('common.status'), render: o => pill(t('pr.st_' + o.status), ST_TONE[o.status]) },
        { label: t('common.date'), render: o => fmtDate(o.completed_at || o.planned_date) || '—' }], list, { onRow: o => showOrder(o.id) })) : empty('🏭', t('pr.noOrders'))));
  }

  async function newOrder() {
    const boms = (await api.get('/production/boms')).items, whs = await api.get('/warehouses');
    if (!boms.length) { toast(t('pr.needRecipe'), 'warn'); st.tab = 'recipes'; draw(); return; }
    formModal({ title: t('pr.newOrder'), fields: [
      { key: 'bom_id', label: t('pr.recipe'), type: 'select', required: true, span: true, options: boms.map(b => ({ value: b.id, label: `${b.name} → ${b.output_name} (max ${b.max_runs})` })) },
      { key: 'runs', label: t('pr.runs'), type: 'number', min: '1', value: 1 },
      { key: 'warehouse_id', label: t('wh.title'), type: 'select', placeholder: t('pr.defaultWh'), options: whs.filter(w => w.active !== 0).map(w => ({ value: w.id, label: w.name })) },
      { key: 'planned_date', label: t('pr.plannedDate'), type: 'date' }, { key: 'note', label: t('ord.note') }],
    onSave: async d => { if (!d.bom_id) throw new Error(t('pr.needRecipe')); const o = await api.post('/production/orders', d); toast(t('common.saved'), 'ok'); st.status = 'planned'; await draw(); showOrder(o.id); } });
  }

  async function showOrder(id) {
    const o = await api.get('/production/orders/' + id);
    const done = o.status === 'done';
    const acts = [];
    if (canWork && o.status === 'planned') {
      acts.push(btn(t('pr.complete'), { kind: 'primary', disabled: !o.can_complete, onclick: () => completeForm(o) }));
      acts.push(btn(t('mt.cancel'), { kind: 'danger', onclick: async () => { if (!await confirmBox(t('pr.cancelAsk'), { danger: true })) return; try { await api.post(`/production/orders/${id}/cancel`); closeModals(); toast(t('common.saved'), 'ok'); draw(); } catch (e) { toast(errMsg(e), 'bad'); } } }));
    }
    modal({ title: `${o.code} · ${o.bom_name}`, wide: true, body: h('div', { class: 'stack' },
      h('div', { class: 'grid g3' },
        tile(t('pr.output'), `${done ? o.output_qty : o.expected_qty} × ${o.output_name}`),
        tile(t('pr.runs'), o.runs), tile(t('common.status'), t('pr.st_' + o.status), ST_TONE[o.status] || '')),
      h('h3', {}, t('pr.components')),
      table([
        { label: t('inv.product'), render: r => prodCell(r.sku, r.name, r.sku, { bold: false }) },
        { label: t('pr.needed'), render: r => r.needed, align: 'end', cls: 'num' },
        ...(done ? [] : [{ label: t('wo.available'), render: r => h('span', { class: r.short ? 'bad' : '' }, r.free), align: 'end', cls: 'num' }, { label: t('pr.short'), render: r => r.short || '—', align: 'end', cls: 'num' }])], o.requirements),
      !done && o.status === 'planned' && !o.can_complete ? h('div', { class: 'notice warn' }, t('pr.shortWarn')) : null,
      done ? h('div', { class: 'grid g3' }, tile(t('pr.material'), money(o.material_cost_p)), tile(t('pr.labour'), money(o.labour_p)), tile(t('pr.unitCost'), money(o.unit_cost_p))) : null,
      done ? h('div', { class: 'muted small' }, `${t('pr.completedBy')}: ${o.completed_name || '—'} · ${fmtDateTime(o.completed_at)} · ${t('bt.batch')}: ${o.code}`) : null,
      o.note ? h('div', { class: 'muted' }, o.note) : null),
    footer: close => [...acts, btn(t('common.close'), { onclick: close })] });
  }

  function completeForm(o) {
    closeModals();
    formModal({ title: `${t('pr.complete')} · ${o.code}`, intro: t('pr.completeHint'), fields: [
      { key: 'output_qty', label: t('pr.actualOutput'), type: 'number', min: '1', value: o.expected_qty, hint: `${t('pr.expected')}: ${o.expected_qty}` },
      { key: 'labour_p', label: t('pr.labour'), type: 'money', value: o.bom_labour_p * o.runs, hint: t('pr.labourHint') },
      { key: 'expiry_date', label: t('inv.expiry'), type: 'date', hint: t('pr.expiryHint'), span: true }],
    saveLabel: t('pr.complete'),
    onSave: async d => { await api.post(`/production/orders/${o.id}/complete`, d); toast(t('pr.completed'), 'ok'); await draw(); showOrder(o.id); } });
  }

  // ------------------------------------------------------------ recipes
  async function recipes() {
    const list = (await api.get('/production/boms?all=1')).items;
    clear(body).append(h('div', { class: 'stack' },
      canWork ? h('div', { class: 'row' }, btn(t('pr.newRecipe'), { kind: 'primary', icon: 'plus', onclick: () => recipeForm() })) : null,
      list.length ? h('div', { class: 'grid g2' }, list.map(b => h('div', { class: 'card stack' },
        h('div', { class: 'row between' }, h('h3', { style: { margin: 0 } }, b.name), b.active ? pill(b.code) : pill(t('pr.inactive'), 'warn')),
        h('div', {}, h('b', {}, `${b.output_qty} × ${b.output_name}`), h('div', { class: 'muted small' }, b.output_sku)),
        h('ul', { class: 'small', style: { margin: 0, paddingInlineStart: '18px' } }, b.items.map(i => h('li', {}, `${i.qty} × ${i.name}`))),
        h('div', { class: 'row between' }, h('span', { class: 'muted small' }, `${t('pr.estCost')}: ${money(b.unit_cost_p)}`), pill(`${t('pr.maxRuns')}: ${b.max_runs}`, b.max_runs ? 'ok' : 'bad')),
        canWork ? h('div', { class: 'row' }, btn(t('common.edit'), { small: true, onclick: () => recipeForm(b) })) : null))) : empty('🧪', t('pr.noRecipes'))));
  }

  async function recipeForm(b) {
    const prods = await loadProducts();
    const dl = h('datalist', { id: 'pr_prod' }, prods.map(p => h('option', { value: `${p.sku} — ${p.name}` })));
    const byLabel = new Map(prods.map(p => [`${p.sku} — ${p.name}`, p]));
    const lab = id => { const p = prods.find(x => x.id === id); return p ? `${p.sku} — ${p.name}` : ''; };
    const name = h('input', { value: b ? b.name : '' }), out = h('input', { list: 'pr_prod', dir: 'ltr', placeholder: t('inv.pickProduct'), value: b ? lab(b.output_product_id) : '' });
    const oq = h('input', { type: 'number', min: 1, dir: 'ltr', value: b ? b.output_qty : 12 }), lab_p = h('input', { type: 'number', step: '0.01', min: 0, dir: 'ltr', value: b ? (b.labour_p / 100).toFixed(2) : '0' });
    const shelf = h('input', { type: 'number', min: 1, dir: 'ltr', value: b && b.shelf_life_days || '' }), notes = h('input', { value: b && b.notes || '' });
    const active = h('input', { type: 'checkbox', checked: !b || !!b.active });
    const rowsBox = h('div', { class: 'stack' }), refs = [];
    const addRow = it => {
      const p = h('input', { list: 'pr_prod', dir: 'ltr', placeholder: t('inv.pickProduct'), value: it ? lab(it.product_id) : '' }), q = h('input', { type: 'number', min: 1, dir: 'ltr', value: it ? it.qty : '' });
      const e = { p, q };
      const row = h('div', { class: 'grid', style: { gridTemplateColumns: '1fr 100px auto', alignItems: 'end' } },
        h('label', { class: 'f' }, t('inv.product'), withPreview(p)), h('label', { class: 'f' }, t('ord.qty'), q), h('button', { class: 'iconbtn', type: 'button', onclick: () => { row.remove(); refs.splice(refs.indexOf(e), 1); } }, '×'));
      refs.push(e); rowsBox.append(row);
    };
    (b ? b.items : [null, null]).forEach(addRow);
    const pid = v => { const p = byLabel.get(v); return p ? p.id : null; };
    modal({ title: b ? `${b.code} · ${b.name}` : t('pr.newRecipe'), wide: true,
      body: h('div', { class: 'stack' }, dl,
        h('div', { class: 'grid g2' }, h('label', { class: 'f', style: { gridColumn: '1 / -1' } }, t('pr.recipeName'), name),
          h('label', { class: 'f', style: { gridColumn: '1 / -1' } }, t('pr.finished'), withPreview(out)), h('label', { class: 'f' }, t('pr.perRun'), oq),
          h('label', { class: 'f' }, t('pr.labourRun'), lab_p), h('label', { class: 'f' }, t('pr.shelf'), shelf), h('label', { class: 'f' }, t('ord.note'), notes)),
        h('h3', {}, t('pr.components')), rowsBox, btn(t('inv.addLine'), { small: true, icon: 'plus', onclick: () => addRow(null) }),
        b ? h('label', { class: 'check' }, active, t('common.active')) : null),
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        try {
          const items = refs.filter(r => r.p.value || r.q.value).map(r => ({ product_id: pid(r.p.value), qty: +r.q.value }));
          if (items.some(i => !i.product_id)) throw new Error(t('err.product_not_found'));
          const data = { name: name.value, output_product_id: pid(out.value), output_qty: +oq.value, labour_p: Math.round(+lab_p.value * 100), shelf_life_days: shelf.value ? +shelf.value : null, notes: notes.value, active: active.checked ? 1 : 0, items };
          if (!data.output_product_id) throw new Error(t('err.product_not_found'));
          if (b) await api.put('/production/boms/' + b.id, data); else await api.post('/production/boms', data);
          toast(t('common.saved'), 'ok'); close(); draw();
        } catch (e) { toast(e.status ? errMsg(e) : e.message, 'bad'); }
      } })] });
  }

  // ------------------------------------------------------------ report
  async function report() {
    const r = await api.get('/production/report?days=' + st.days);
    clear(body).append(h('div', { class: 'stack' },
      h('div', { class: 'row between', style: { flexWrap: 'wrap' } },
        h('div', { class: 'chips' }, [30, 90, 365].map(d => h('button', { class: 'chip ' + (st.days === d ? 'on' : ''), onclick: () => { st.days = d; draw(); } }, t('pr.lastDays', { n: d })))),
        h('a', { class: 'btn', href: '/api/v1/production/report?format=csv', download: '' }, svg('download'), t('common.export'))),
      h('div', { class: 'grid g3' }, tile(t('pr.ordersDone'), r.orders), tile(t('pr.unitsMade'), r.produced), tile(t('pr.yield'), r.yield_pct == null ? '—' : r.yield_pct + '%', r.yield_pct != null && r.yield_pct < 90 ? 'warn' : ''),
        tile(t('pr.material'), money(r.material_p)), tile(t('pr.labour'), money(r.labour_p)), tile(t('pr.costPerUnit'), r.cost_per_unit_p == null ? '—' : money(r.cost_per_unit_p))),
      h('div', { class: 'muted small' }, t('pr.reportNote'))));
  }

  draw();
}
