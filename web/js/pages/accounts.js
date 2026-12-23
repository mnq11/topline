import { t, getLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { statementModal } from '../statement.js';
import { h, btn, svg, money, badge, pill, table, toast, modal, confirmBox, debounce, fmtDate, empty, clear, spinner, catName, poundsToPence, pthumb } from '../ui.js';

const STAFF = ['warehouse', 'accountant', 'driver'];

export default async function (view, params, ctx) {
  const { S } = ctx, isAdmin = S.user.role === 'admin';
  ctx.setTitle(isAdmin ? t('nav.accounts') : t('acc.myCustomers'));
  const st = { tab: params.query.get('tab') || 'all', q: '' };
  const box = h('div', {}), tabs = h('div', { class: 'tabs' });
  let all = [];

  async function load() { all = await api.get('/accounts'); draw(); }

  function draw() {
    const pending = all.filter(a => a.status === 'pending_approval').length;
    const tabList = isAdmin ? [['all', t('common.all')], ['distributor', t('acc.distributors')], ['customer', t('acc.customers')], ['staff', t('acc.staff')], ['pending', t('acc.pending') + (pending ? ` (${pending})` : '')]] : [['all', t('common.all')], ['pending', t('acc.pending') + (pending ? ` (${pending})` : '')]];
    clear(tabs).append(...tabList.map(([k, l]) => h('button', { class: 'tab ' + (st.tab === k ? 'on' : ''), onclick: () => { st.tab = k; draw(); } }, l)));
    const q = st.q.trim().toLowerCase();
    const rows = all.filter(a => (st.tab === 'all' || (st.tab === 'pending' ? a.status === 'pending_approval' : st.tab === 'staff' ? STAFF.includes(a.role) : a.role === st.tab)) &&
      (!q || [a.name, a.business_name, a.email, a.code].some(x => (x || '').toLowerCase().includes(q))));
    clear(box);
    if (!rows.length) return box.append(h('div', { class: 'card' }, empty('👥', t('acc.none'))));
    box.append(h('div', { class: 'card flush' }, table([
      { label: t('acc.name'), render: a => h('div', {}, h('b', {}, a.business_name || a.name), h('div', { class: 'muted small' }, (a.business_name ? a.name + ' · ' : '') + a.code + (a.city ? ' · ' + a.city : '')), h('div', { class: 'muted small', dir: 'ltr', style: { textAlign: 'start' } }, a.email)) },
      isAdmin ? { label: t('acc.role'), render: a => t('role.' + a.role) } : null,
      isAdmin ? { label: t('acc.owner'), render: a => a.role === 'customer' ? (a.owner_name || '—') : '—' } : null,
      { label: t('common.status'), render: a => badge('account', a.status) },
      { label: t('acc.outstanding'), render: a => a.role === 'customer' ? (a.outstanding_p ? money(a.outstanding_p) : '—') : (a.customer_count != null ? t('acc.nCustomers', { n: a.customer_count }) : '—'), align: 'end' },
      { label: '', render: a => actions(a) },
    ].filter(Boolean), rows)));
  }

  function actions(a) {
    const out = [];
    if (a.role === 'admin') return '';
    if (isAdmin && a.status === 'pending_approval') out.push(btn(t('acc.approve'), { small: true, kind: 'primary', icon: 'check', onclick: async () => { try { await api.patch(`/admin/accounts/${a.id}/approve`); toast(t('acc.approved'), 'ok'); load(); } catch (e) { toast(errMsg(e), 'bad'); } } }));
    out.push(btn('', { small: true, icon: 'edit', title: t('common.edit'), onclick: () => form(a) }));
    if (!STAFF.includes(a.role)) out.push(btn('', { small: true, icon: 'eyeoff', title: t('acc.hidden'), onclick: () => hiddenDialog(a) }));
    if (a.role === 'customer') out.push(btn('', { small: true, icon: 'invoices', title: t('stmt.title'), onclick: () => statementModal(a.id, a.business_name || a.name) }));
    if (a.role === 'customer') out.push(btn('', { small: true, icon: 'catalog', title: t('acc.viewCatalog'), onclick: () => ctx.nav('catalog?as=' + a.id) }));
    if (isAdmin) {
      out.push(btn('', { small: true, icon: 'key', title: t('acc.resetPw'), onclick: async () => { if (await confirmBox(t('acc.resetConfirm', { name: a.name }))) try { const r = await api.post(`/admin/accounts/${a.id}/reset-password`); showPassword(a.name, r.temp_password); } catch (e) { toast(errMsg(e), 'bad'); } } }));
      if (a.status === 'active') out.push(btn(t('acc.suspend'), { small: true, kind: 'danger', onclick: () => setStatus(a, 'suspended') }));
      if (a.status === 'suspended') out.push(btn(t('acc.activate'), { small: true, onclick: () => setStatus(a, 'active') }));
    }
    return h('div', { class: 'row nw named', style: { gap: '6px' } }, out);
  }

  async function setStatus(a, status) {
    if (status === 'suspended' && !await confirmBox(t('acc.suspendConfirm', { name: a.name }), { danger: true })) return;
    try { await api.patch(`/admin/accounts/${a.id}/status`, { status }); toast(t('common.saved'), 'ok'); load(); } catch (e) { toast(errMsg(e), 'bad'); }
  }

  function showPassword(name, pw) {
    modal({ title: t('acc.tempPassword'), body: h('div', { class: 'stack' }, h('div', {}, t('acc.tempPasswordHelp', { name })),
      h('div', { class: 'card', style: { textAlign: 'center', fontSize: '26px', fontWeight: 800, letterSpacing: '2px', direction: 'ltr', userSelect: 'all' } }, pw)),
      footer: close => [btn(t('acc.copy'), { onclick: () => { navigator.clipboard && navigator.clipboard.writeText(pw); toast(t('acc.copied'), 'ok'); } }), btn(t('common.close'), { kind: 'primary', onclick: close })] });
  }

  async function form(a) {
    const isNew = !a;
    const dists = isAdmin ? all.filter(x => x.role === 'distributor' && x.status === 'active') : [];
    const f = {}, fld = (k, label, el) => { f[k] = el; return h('label', { class: 'f' }, label, el); };
    const role = isAdmin && isNew ? h('select', { onchange: sync }, h('option', { value: 'customer' }, t('role.customer')), h('option', { value: 'distributor' }, t('role.distributor')), ['warehouse', 'accountant', 'driver'].map(r => h('option', { value: r }, t('role.' + r)))) : null;
    const owner = isAdmin && isNew ? h('select', {}, h('option', { value: '' }, t('acc.ownerAdmin')), dists.map(d => h('option', { value: d.id }, d.business_name || d.name))) : null;
    const ownerLabel = owner ? h('label', { class: 'f' }, t('acc.owner'), owner) : null;
    function sync() { if (ownerLabel) ownerLabel.hidden = role.value !== 'customer'; }
    const v = k => (a && a[k]) || '';
    const credit = h('input', { inputmode: 'decimal', dir: 'ltr', placeholder: t('acc.noLimit'), value: a && a.credit_limit_p != null ? (a.credit_limit_p / 100).toFixed(2) : '' });
    const terms = h('input', { type: 'number', min: 0, max: 365, dir: 'ltr', placeholder: t('acc.default'), value: a && a.payment_terms_days != null ? a.payment_terms_days : '' });
    const hold = h('input', { type: 'checkbox', checked: !!(a && a.credit_hold) });
    const body = h('div', { class: 'stack' },
      !isAdmin && isNew ? h('div', { class: 'notice' }, t('acc.pendingHelp')) : null,
      h('div', { class: 'grid g2' }, role ? h('label', { class: 'f' }, t('acc.role'), role) : null, ownerLabel,
        fld('name', t('acc.contact'), h('input', { value: v('name') })), fld('business_name', t('acc.business'), h('input', { value: v('business_name') })),
        isNew ? fld('email', t('login.email'), h('input', { type: 'email', dir: 'ltr' })) : null, fld('phone', t('acc.phone'), h('input', { value: v('phone'), dir: 'ltr' })),
        fld('address', t('acc.address'), h('input', { value: v('address') })), fld('city', t('acc.city'), h('input', { value: v('city') })), fld('postcode', t('acc.postcode'), h('input', { value: v('postcode'), dir: 'ltr' })),
        isNew ? fld('password', t('acc.passwordOpt'), h('input', { type: 'text', dir: 'ltr', placeholder: t('acc.passwordPh') })) : null),
      isAdmin && a && a.role !== 'admin' && !STAFF.includes(a.role) ? h('div', { class: 'stack' }, h('h3', {}, t('acc.creditTitle')), h('div', { class: 'grid g3' },
        h('label', { class: 'f' }, t('acc.creditLimit'), credit, h('span', { class: 'hint' }, t('acc.creditHint'))),
        h('label', { class: 'f' }, t('acc.terms'), terms, h('span', { class: 'hint' }, t('acc.termsHint'))),
        h('label', { class: 'check', style: { alignSelf: 'center' } }, hold, t('acc.creditHold')))) : null);
    sync();
    modal({
      title: isNew ? t('acc.new') : a.name, body, wide: true,
      footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        const data = {}; for (const k of Object.keys(f)) data[k] = f[k].value;
        try {
          if (isNew) {
            if (role) data.role = role.value; if (owner && owner.value && role.value === 'customer') data.owner_id = owner.value;
            const r = await api.post('/accounts', data); close(); toast(t('common.saved'), 'ok'); await load();
            if (r.temp_password) showPassword(r.name, r.temp_password);
          } else {
            if (isAdmin && !STAFF.includes(a.role)) {
              data.credit_limit_p = credit.value.trim() === '' ? null : poundsToPence(credit.value);
              if (data.credit_limit_p !== null && !(data.credit_limit_p >= 0)) return toast(t('err.invalid_amount'), 'bad');
              data.payment_terms_days = terms.value.trim() === '' ? null : +terms.value; data.credit_hold = hold.checked;
            }
            await api.patch('/accounts/' + a.id, data); close(); toast(t('common.saved'), 'ok'); load(); }
        } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  async function hiddenDialog(a) {
    const { hidden, products } = await api.get(`/accounts/${a.id}/visibility`);
    const set = new Set(hidden), q = h('input', { type: 'search', placeholder: t('cat.search') });
    const grid = h('div', {});
    const cats = new Map(); products.forEach(p => { if (!cats.has(p.category)) cats.set(p.category, []); cats.get(p.category).push(p); });
    const draw = () => {
      const s = q.value.trim().toLowerCase(); clear(grid);
      for (const [slug, list] of cats) {
        const shown = list.filter(p => !s || p.name.toLowerCase().includes(s) || p.sku.toLowerCase().includes(s)); if (!shown.length) continue;
        grid.append(h('div', { class: 'row between', style: { marginTop: '10px' } }, h('h3', {}, catName(list[0])),
          h('div', { class: 'row' }, btn(t('acc.hideAll'), { small: true, onclick: () => { shown.forEach(p => set.add(p.id)); draw(); } }), btn(t('acc.showAll'), { small: true, onclick: () => { shown.forEach(p => set.delete(p.id)); draw(); } }))),
          h('div', { class: 'pickgrid' }, shown.map(p => h('label', { class: 'pc' }, h('input', { type: 'checkbox', checked: set.has(p.id), onchange: e => e.target.checked ? set.add(p.id) : set.delete(p.id) }), pthumb(p.sku, 'sm'), h('span', { dir: 'ltr' }, p.name)))));
      }
    };
    q.addEventListener('input', debounce(draw, 120)); draw();
    modal({
      title: t('acc.hiddenFor', { name: a.business_name || a.name }), wide: true,
      body: h('div', { class: 'stack' }, h('div', { class: 'notice' }, a.role === 'distributor' ? t('acc.hiddenHelpDist') : t('acc.hiddenHelp')), q, grid),
      footer: close => [h('span', { class: 'muted small grow' }, ''), btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), { kind: 'primary', onclick: async () => {
        try { await api.put(`/accounts/${a.id}/hidden-products`, { product_ids: [...set] }); toast(t('common.saved'), 'ok'); close(); } catch (e) { toast(errMsg(e), 'bad'); }
      } })],
    });
  }

  view.append(h('div', { class: 'stack' }, h('div', { class: 'row' }, h('div', { class: 'grow', style: { minWidth: '200px' } },
    h('input', { type: 'search', placeholder: t('acc.searchPh'), oninput: debounce(e => { st.q = e.target.value; draw(); }, 150) })),
    btn(t('acc.new'), { kind: 'primary', icon: 'plus', onclick: () => form(null) })), tabs, box));
  await load();
}
