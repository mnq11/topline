import { t, getLang, setLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, modal, toast, pthumb } from '../ui.js';

// /app is the door for customers and distributors, /staff the one for employees; the first never mentions the second
const STAFF = /^\/staff\/?$/.test(location.pathname);
const DEMO = STAFF ? ['admin', 'accountant', 'warehouse', 'driver'] : ['customer', 'distributor'];   // one-click sign-in, server-side, demo deployments and dev only

const COLLAGE = ['EN-001', 'JU-001', 'TE-001', 'SP-001', 'GH-001', 'SN-001', 'PF-001', 'HO-001'];
const collage = () => h('div', { class: 'collage', 'aria-hidden': 'true' }, COLLAGE.map(s => pthumb(s, 'xl')));

export default function (root, ctx, onSuccess) {
  const email = h('input', { type: 'email', autocomplete: 'username', required: true, dir: 'ltr' });
  const pass = h('input', { type: 'password', autocomplete: 'current-password', required: true, dir: 'ltr' });
  const err = h('div', { class: 'notice bad', hidden: true });
  const go = h('button', { class: 'btn primary', type: 'submit', style: { justifyContent: 'center' } }, t('login.submit'));
  const form = h('form', { class: 'stack', onsubmit: async e => {
    e.preventDefault(); err.hidden = true; go.disabled = true;
    try { await api.post('/auth/login', { email: email.value, password: pass.value }); await onSuccess(); }
    catch (ex) { err.textContent = errMsg(ex); err.hidden = false; }
    finally { go.disabled = false; }
  } },
    h('div', { class: 'row between' }, h('h1', {}, t(STAFF ? 'login.staff' : 'login.title')),
      h('button', { class: 'btn sm', type: 'button', onclick: () => { setLang(getLang() === 'ar' ? 'en' : 'ar'); location.reload(); } }, svg('globe'), getLang() === 'ar' ? 'English' : 'العربية')),
    h('label', { class: 'f' }, t('login.email'), email), h('label', { class: 'f' }, t('login.password'), pass), err, go,
    h('button', { class: 'btn sm', type: 'button', onclick: () => forgot(email.value) }, t('login.forgot')),
    STAFF ? null : h('a', { class: 'small', href: '/#contact', style: { textAlign: 'center' } }, t('login.noAccount')),
    ctx.S.demo ? h('div', { class: 'muted small' }, t('login.demo')) : null,
    ctx.S.demo ? h('div', { class: 'demo', role: 'group', 'aria-label': t('login.demo') }, DEMO.map(role => h('button', { class: 'btn sm demo-btn', type: 'button', 'data-role': role, onclick: async e => {
      const b = e.currentTarget; err.hidden = true; document.querySelectorAll('.demo-btn').forEach(x => { x.disabled = true; });
      try { await api.post('/auth/demo-login', { role }); await onSuccess(); }
      catch (ex) { err.textContent = errMsg(ex); err.hidden = false; document.querySelectorAll('.demo-btn').forEach(x => { x.disabled = false; }); }
    } }, svg('user'), t('role.' + role)))) : null);
  form.prepend(h('a', { class: 'mlogo-link', href: '/', title: 'Topline' }, h('img', { class: 'mlogo', src: '/media/brand/logo.png', alt: 'Topline Wholesale Group', width: 200, height: 53 })));
  root.append(h('div', { class: 'login' },
    h('div', { class: 'hero' }, h('div', { class: 'brand' }, h('a', { href: '/', title: 'Topline' }, h('img', { src: '/media/brand/logo-white.png', alt: 'Topline Wholesale Group', width: 176, height: 46 }))),
      h('p', {}, t('login.tagline')), collage()),
    h('div', { class: 'formside' }, form)));
}

function forgot(prefill) {
  const em = h('input', { type: 'email', autocomplete: 'username', dir: 'ltr', value: prefill || '', required: true });
  modal({
    title: t('login.forgot'),
    body: h('div', { class: 'stack' }, h('p', { class: 'muted' }, t('rs.forgotHelp')), h('label', { class: 'f' }, t('login.email'), em)),
    footer: close => [btn(t('common.cancel'), { onclick: close }), btn(t('rs.send'), {
      kind: 'primary', onclick: async () => {
        try { await api.post('/auth/forgot', { email: em.value }); toast(t('rs.sent'), 'ok'); close(); } catch (e) { toast(errMsg(e), 'bad'); }
      },
    })],
  });
}
