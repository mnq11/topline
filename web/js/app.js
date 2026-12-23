// App shell: session, navigation per role, hash router, language switch.
import { t, getLang, setLang } from './i18n.js';
import { api, errMsg } from './api.js';
import { openCart, saveCart } from './cart.js';
import { h, svg, clear, toast, modal, btn, spinner, setProductImages } from './ui.js';

const S = { user: null, settings: {}, unread: 0, dev: false, demo: false, cart: openCart(null) };
// Menu per role: [section, pages]. A section without a name is always open; the others fold, and the one in use opens by itself.
const MENU = {
  admin: [['', ['dashboard', 'orders', 'catalog', 'invoices']],
    ['sales', ['neworder', 'offers', 'pos', 'whatsapp', 'crm', 'support', 'backorders']],
    ['stock', ['inventory', 'warehouses', 'warehouseops', 'production', 'quality']],
    ['delivery', ['deliveries', 'fleet']],
    ['buying', ['purchasing', 'costing', 'pricing']],
    ['money', ['receivables', 'expenses', 'profits', 'accounting', 'cashflow']],
    ['admin', ['accounts', 'hr', 'maintenance', 'integrations', 'outbox', 'system', 'settings']]],
  distributor: [['', ['dashboard', 'catalog', 'neworder', 'orders', 'invoices', 'profits', 'accounts']], ['more', ['offers', 'backorders', 'inventory', 'warehouses', 'support']]],
  customer: [['', ['dashboard', 'catalog', 'offers', 'orders', 'invoices', 'support']]],
  warehouse: [['', ['dashboard', 'inventory', 'warehouseops', 'deliveries', 'orders']], ['stock', ['purchasing', 'warehouses', 'backorders', 'production', 'quality', 'pos']], ['more', ['fleet', 'maintenance', 'hr']]],
  accountant: [['', ['dashboard', 'invoices', 'receivables', 'expenses', 'purchasing', 'accounting']], ['money', ['profits', 'cashflow', 'integrations', 'orders']], ['more', ['inventory', 'production', 'quality', 'fleet', 'maintenance', 'hr', 'support']]],
  driver: [['', ['dashboard', 'deliveries', 'fleet', 'hr']]],
};
// the bar at the bottom of a phone: the pages each role opens all day
const TABS = { admin: ['dashboard', 'orders', 'catalog', 'invoices'], distributor: ['dashboard', 'catalog', 'orders', 'invoices'], customer: ['dashboard', 'catalog', 'orders', 'invoices'],
  warehouse: ['dashboard', 'inventory', 'warehouseops', 'deliveries'], accountant: ['dashboard', 'invoices', 'receivables', 'expenses'], driver: ['dashboard', 'deliveries', 'fleet', 'hr'] };
const BUYERS = ['admin', 'distributor', 'customer'];
// every page a role may open; the basket and the notifications are reached from the top bar, the divider pages from the catalogue
const pagesOf = role => [...MENU[role].flatMap(g => g[1]), 'notifications', ...(BUYERS.includes(role) ? ['cart'] : []), ...(role === 'admin' ? ['covers'] : [])];
export const navLabel = n => { const k = `nav.${n}.${S.user && S.user.role}`, v = t(k); return v === k ? t('nav.' + n) : v; };
const ROUTE_PATH = { neworder: 'new-order' };
const PAGES = {
  dashboard: () => import('./pages/dashboard.js'), catalog: () => import('./pages/catalog.js'),
  neworder: () => import('./pages/neworder.js'), orders: () => import('./pages/orders.js'),
  backorders: () => import('./pages/backorders.js'), inventory: () => import('./pages/inventory.js'),
  invoices: () => import('./pages/invoices.js'), accounts: () => import('./pages/accounts.js'),
  warehouses: () => import('./pages/warehouses.js'), purchasing: () => import('./pages/purchasing.js'), accounting: () => import('./pages/accounting.js'), receivables: () => import('./pages/receivables.js'), deliveries: () => import('./pages/deliveries.js'), outbox: () => import('./pages/outbox.js'), fleet: () => import('./pages/fleet.js'), maintenance: () => import('./pages/maintenance.js'), warehouseops: () => import('./pages/warehouseops.js'), quality: () => import('./pages/quality.js'), production: () => import('./pages/production.js'), hr: () => import('./pages/hr.js'), pos: () => import('./pages/pos.js'), crm: () => import('./pages/crm.js'), whatsapp: () => import('./pages/whatsapp.js'), cashflow: () => import('./pages/cashflow.js'), integrations: () => import('./pages/integrations.js'), support: () => import('./pages/support.js'), system: () => import('./pages/system.js'), pricing: () => import('./pages/pricing.js'), costing: () => import('./pages/costing.js'),
  notifications: () => import('./pages/notifications.js'), settings: () => import('./pages/settings.js'),
  expenses: () => import('./pages/expenses.js'), cart: () => import('./pages/cart.js'), covers: () => import('./pages/covers.js'), offers: () => import('./pages/offers.js'), profits: () => import('./pages/profits.js'),
  login: () => import('./pages/login.js'),
};
const root = document.getElementById('app');
let view = null, titleEl = null, pollTimer = null, renderSeq = 0;

const ctx = {
  S, nav: path => { location.hash = '#/' + path; },
  setTitle: txt => { const n = parseHash().name || 'dashboard'; if (txt === t('nav.' + n)) txt = navLabel(n); if (titleEl) titleEl.textContent = txt; document.title = txt + ' · Topline'; },
  refreshBadge, route: () => parseHash(),
  reload: () => render(),
};

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  const parts = path.split('/').filter(Boolean);
  let name = parts[0] || '';
  if (name === 'new-order') name = 'neworder';
  return { name, id: parts[1], query: new URLSearchParams(qs || ''), parts };
}

async function boot() {
  applyLang();
  try { const cfg = await api.get('/auth/config'); S.dev = !!cfg.dev; S.demo = !!cfg.demo; } catch (e) { S.dev = false; S.demo = false; }
  try {
    const me = await api.get('/auth/me');
    adopt(me);
  } catch (e) { S.user = null; }
  window.addEventListener('hashchange', () => { document.querySelectorAll('#toasts .act').forEach(x => x.remove()); render(); });      // an offer to go somewhere is over once you went
  window.addEventListener('unauth', () => { S.user = null; stopPolling(); render(); });
  render();
}

function adopt(me) {
  S.user = me.account; S.cart = openCart(me.account); S.settings = me.settings || S.settings; S.unread = me.unread || 0; S.dev = !!me.dev;
  startPolling();
  if (S.user.role !== 'driver') api.get('/products').then(setProductImages).catch(() => {});      // the driver has no catalogue
}

function applyLang() {
  document.documentElement.lang = getLang();
  document.documentElement.dir = getLang() === 'ar' ? 'rtl' : 'ltr';
}

async function render() {
  closeMenu();
  const seq = ++renderSeq;                       // a slower, older render must never paint over a newer one
  if (!S.user && parseHash().name === 'reset') {
    const mod = await import('./pages/reset.js');
    if (seq !== renderSeq) return;
    clear(root);
    mod.default(root, parseHash().query.get('token') || '', () => { toast(t('user.pwChanged'), 'ok'); history.replaceState(null, '', location.pathname); render(); });
    return;
  }
  if (!S.user) {
    const mod = await PAGES.login();
    if (seq !== renderSeq) return;               // logging out fires both hashchange and an explicit render(): draw the login once
    clear(root);
    mod.default(root, ctx, async () => { const me = await api.get('/auth/me'); adopt(me); location.hash = '#/dashboard'; render(); });
    return;
  }
  const r = parseHash();
  const allowed = pagesOf(S.user.role);
  let name = allowed.includes(r.name) ? r.name : 'dashboard';
  if (name !== r.name) { history.replaceState(null, '', '#/' + (ROUTE_PATH[name] || name)); }
  if (!document.getElementById('shell')) buildShell();
  markNav(name);
  clear(view).append(spinner());
  const mod = await PAGES[name]();
  const page = h('div', { style: { display: 'contents' } });
  try { await mod.default(page, { id: r.id, query: r.query, parts: r.parts }, ctx); }
  catch (e) { page.append(h('div', { class: 'notice bad' }, errMsg(e))); console.error(e); }
  if (seq !== renderSeq) return;
  clear(view).append(page);
  window.scrollTo(0, 0);
}

function closeMenu() {
  document.body.classList.remove('menu');
  const b = document.querySelector('.burger'); if (b) b.setAttribute('aria-expanded', 'false');
}
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && document.body.classList.contains('menu') && !document.querySelector('.modal-bg')) { closeMenu(); const b = document.querySelector('.burger'); if (b) b.focus(); }
});

function buildShell() {
  clear(root);
  titleEl = h('h1', {});
  view = h('main', { class: 'page', id: 'view', tabindex: -1 });
  const side = h('aside', { class: 'side' },
    h('div', { class: 'brand' }, h('img', { src: '/media/brand/logo-white.png', alt: 'Topline Trading & Distribution', width: 176, height: 46 })),
    h('nav', { class: 'nav', id: 'nav', 'aria-label': t('a11y.menu') }, MENU[S.user.role].map(([sec, pages]) => {
      const links = pages.map(n => h('a', { href: '#/' + (ROUTE_PATH[n] || n), 'data-n': n }, svg(n), h('span', {}, navLabel(n))));
      return sec ? h('details', { class: 'navsec' }, h('summary', {}, h('span', {}, t('navs.' + sec)), svg('chevD')), links) : links;
    })),
    h('div', { class: 'who' }, h('b', {}, ['distributor', 'customer'].includes(S.user.role) ? S.user.business_name || S.user.name : S.user.name), t('role.' + S.user.role)));
  const top = h('header', { class: 'top' },
    h('button', { class: 'iconbtn burger', 'aria-label': t('a11y.menu'), 'aria-controls': 'nav', 'aria-expanded': 'false', onclick: e => { const on = document.body.classList.toggle('menu'); e.currentTarget.setAttribute('aria-expanded', String(on)); } }, svg('menu')),
    titleEl,
    BUYERS.includes(S.user.role) ? h('button', { class: 'iconbtn', id: 'cartbtn', title: t('nav.cart'), 'aria-label': t('nav.cart'), onclick: () => ctx.nav('cart') }, svg('cart'), h('span', { class: 'dot', id: 'cartdot', hidden: true })) : null,
    h('button', { class: 'iconbtn', title: t('nav.notifications'), onclick: () => ctx.nav('notifications') }, svg('notifications'),
      h('span', { class: 'dot', id: 'bell', hidden: !S.unread }, S.unread)),
    h('button', { class: 'btn sm lang', 'aria-label': getLang() === 'ar' ? 'English' : 'العربية', onclick: () => { setLang(getLang() === 'ar' ? 'en' : 'ar'); applyLang(); buildShell(); render(); } }, svg('globe'), h('span', {}, getLang() === 'ar' ? 'English' : 'العربية')),
    h('button', { class: 'iconbtn', title: S.user.name, onclick: userMenu }, svg('user')));
  root.append(h('a', { class: 'skip', href: '#view', onclick: e => { e.preventDefault(); view.focus(); } }, t('a11y.skip')), h('div', { id: 'shell', style: { display: 'contents' } }, side, h('div', { class: 'scrim', onclick: closeMenu }),
    h('div', { class: 'main' }, top, view),
    h('nav', { class: 'tabbar', id: 'tabbar', 'aria-label': t('a11y.quick') }, TABS[S.user.role].map(n => h('a', { href: '#/' + n, 'data-n': n }, svg(n), h('span', {}, navLabel(n)))),
      S.user.role === 'driver' ? null : h('button', { type: 'button', onclick: () => document.querySelector('.burger').click() }, svg('menu'), h('span', {}, t('nav.more'))))));
  saveCart();                                    // paints the basket count
}

function markNav(name) {
  document.querySelectorAll('#nav a, #tabbar a').forEach(a => { const on = a.dataset.n === name; a.classList.toggle('on', on); if (on) { a.setAttribute('aria-current', 'page'); const d = a.closest('details'); if (d) d.open = true; } else a.removeAttribute('aria-current'); });
}

function userMenu() {
  const u = S.user;
  modal({
    title: u.name,
    body: h('div', { class: 'stack' },
      h('div', { class: 'muted' }, u.email, ' · ', t('role.' + u.role)),
      btn(t('user.changePassword'), { icon: 'key', onclick: changePassword }),
      btn(t('prefs.title'), { icon: 'notifications', onclick: notifySettings }),
      btn(t('user.logout'), { icon: 'logout', kind: 'danger', onclick: async () => { await api.post('/auth/logout'); S.user = null; stopPolling(); location.hash = ''; render(); document.querySelector('.modal-bg')?.remove(); } })),
  });
}

function changePassword() {
  const old = h('input', { type: 'password', autocomplete: 'current-password' });
  const nw = h('input', { type: 'password', autocomplete: 'new-password' });
  document.querySelector('.modal-bg')?.remove();
  modal({
    title: t('user.changePassword'),
    body: h('div', { class: 'stack' }, h('label', { class: 'f' }, t('user.oldPassword'), old), h('label', { class: 'f' }, t('user.newPassword'), nw, h('span', { class: 'hint' }, t('user.pwHint')))),
    footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), {
      kind: 'primary', onclick: async () => {
        try { await api.post('/auth/change-password', { old_password: old.value, new_password: nw.value }); S.user.must_change_password = 0; toast(t('user.pwChanged'), 'ok'); close(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      },
    })],
  });
}
ctx.changePassword = changePassword;

function notifySettings() {
  const u = S.user;
  document.querySelector('.modal-bg')?.remove();
  const em = h('input', { type: 'checkbox', checked: !!u.notify_email }), wa = h('input', { type: 'checkbox', checked: !!u.notify_whatsapp }), of = h('input', { type: 'checkbox', checked: !u.offers_opt_out });
  const num = h('input', { type: 'tel', dir: 'ltr', placeholder: '+447700900123', value: u.whatsapp_number || '' });
  modal({
    title: t('prefs.title'),
    body: h('div', { class: 'stack' }, h('p', { class: 'muted small' }, t('prefs.help')),
      h('label', { class: 'check' }, em, t('prefs.email', { email: u.email })),
      h('label', { class: 'check' }, wa, t('prefs.whatsapp')), u.role === 'customer' ? h('label', { class: 'check' }, of, t('prefs.offers')) : null,
      h('label', { class: 'f' }, t('prefs.number'), num, h('span', { class: 'hint' }, t('prefs.numberHint')))),
    footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('common.save'), {
      kind: 'primary', onclick: async () => {
        try { S.user = Object.assign(S.user, await api.patch('/auth/preferences', { notify_email: em.checked, notify_whatsapp: wa.checked, offers_opt_out: !of.checked, whatsapp_number: num.value })); toast(t('prefs.saved'), 'ok'); close(); }
        catch (e) { toast(errMsg(e), 'bad'); }
      },
    })],
  });
}

async function refreshBadge() {
  if (!S.user) return;
  try {
    const r = await api.get('/notifications?unread=1');
    S.unread = r.unread;
    const bell = document.getElementById('bell');
    if (bell) { bell.textContent = S.unread; bell.hidden = !S.unread; }
  } catch (e) { /* offline */ }
}
function startPolling() { stopPolling(); pollTimer = setInterval(refreshBadge, 30000); }
function stopPolling() { clearInterval(pollTimer); }

if ('serviceWorker' in navigator) { window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => { /* needs https or localhost */ })); }
window.addEventListener('offline', () => toast(t('app.offline'), 'bad'));
window.addEventListener('online', () => toast(t('app.online'), 'ok'));

boot();
