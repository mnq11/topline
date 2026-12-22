// Set a new password from the emailed link (#/reset?token=...). Shown to signed-out visitors only.
import { t, getLang, setLang } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, svg, pthumb } from '../ui.js';

const COLLAGE = ['EN-001', 'JU-001', 'TE-001', 'SP-001', 'GH-001', 'SN-001', 'PF-001', 'HO-001'];
const collage = () => h('div', { class: 'collage', 'aria-hidden': 'true' }, COLLAGE.map(s => pthumb(s, 'xl')));

export default function (root, token, done) {
  const nw = h('input', { type: 'password', autocomplete: 'new-password', required: true, dir: 'ltr', minlength: 8 });
  const again = h('input', { type: 'password', autocomplete: 'new-password', required: true, dir: 'ltr', minlength: 8 });
  const err = h('div', { class: 'notice bad', hidden: true });
  const form = h('form', { class: 'stack', onsubmit: async e => {
    e.preventDefault(); err.hidden = true;
    if (nw.value !== again.value) { err.textContent = t('rs.mismatch'); err.hidden = false; return; }
    try { await api.post('/auth/reset', { token, new_password: nw.value }); done(); }
    catch (ex) { err.textContent = errMsg(ex); err.hidden = false; }
  } },
    h('div', { class: 'row between' }, h('h1', {}, t('rs.title')),
      h('button', { class: 'btn sm', type: 'button', onclick: () => { setLang(getLang() === 'ar' ? 'en' : 'ar'); location.reload(); } }, svg('globe'), getLang() === 'ar' ? 'English' : 'العربية')),
    h('p', { class: 'muted' }, t('rs.help')),
    h('label', { class: 'f' }, t('user.newPassword'), nw, h('span', { class: 'hint' }, t('user.pwHint'))),
    h('label', { class: 'f' }, t('rs.again'), again), err,
    h('button', { class: 'btn primary', type: 'submit', style: { justifyContent: 'center' } }, t('rs.submit')),
    btn(t('rs.backToLogin'), { onclick: () => { location.hash = ''; location.reload(); } }));
  form.prepend(h('img', { class: 'mlogo', src: '/media/brand/logo.png', alt: 'Topline Trading & Distribution', width: 200, height: 53 }));
  root.append(h('div', { class: 'login' },
    h('div', { class: 'hero' }, h('div', { class: 'brand' }, h('img', { src: '/media/brand/logo-white.png', alt: 'Topline Trading & Distribution', width: 176, height: 46 })), h('p', {}, t('login.tagline')), collage()),
    h('div', { class: 'formside' }, form)));
}
