import { t } from '../i18n.js';
import { api, errMsg } from '../api.js';
import { h, btn, toast, confirmBox, svg } from '../ui.js';

export default async function (view, params, ctx) {
  ctx.setTitle(t('nav.settings'));
  const { S } = ctx, [s, iv] = await Promise.all([api.get('/settings'), api.get('/admin/invoice-settings')]);
  const f = {};
  const fld = (k, label, el, hint) => { f[k] = el; return h('label', { class: 'f' }, label, el, hint ? h('span', { class: 'hint' }, hint) : null); };
  const num = (k, min, max) => h('input', { type: 'number', min, max, value: s[k], dir: 'ltr' });
  f.expc = h('input', { type: 'checkbox', checked: s.show_expiry_customers === '1' });
  f.vat = h('input', { type: 'checkbox', checked: s.vat_registered === '1' });

  const save = async () => {
    try {
      const r = await api.put('/admin/settings', {
        reservation_hold_days: f.hold.value, expiry_warning_hours: f.warn.value, invoice_terms_days: f.terms.value, vat_registered: f.vat.checked ? 1 : 0,
        expiry_alert_days: f.exp.value, show_expiry_customers: f.expc.checked ? 1 : 0, min_margin_pct: f.mm.value,
        company_name: f.name.value, company_address: f.addr.value, company_phone: f.phone.value, company_vat_no: f.vatno.value,
      });
      S.settings = r; toast(t('common.saved'), 'ok');
    } catch (e) { toast(errMsg(e), 'bad'); }
  };

  const g = {};
  const inp = (k, o = {}) => (g[k] = h('input', Object.assign({ value: iv[k] || '', dir: 'ltr', autocomplete: 'off' }, o)));
  const area = (k, rows, max) => (g[k] = h('textarea', { rows, maxLength: max, dir: 'auto' }, iv[k] || ''));
  const lab = (k, el, hint) => h('label', { class: 'f' }, k, el, hint ? h('span', { class: 'hint' }, hint) : null);
  g.inv_show_bank = h('input', { type: 'checkbox', checked: iv.inv_show_bank !== '0' });
  const saveInvoice = async () => {
    try {
      const r = await api.put('/admin/invoice-settings', Object.fromEntries(Object.entries(g).map(([k, el]) => [k, el.type === 'checkbox' ? el.checked : el.value])));
      for (const [k, el] of Object.entries(g)) if (el.type !== 'checkbox') el.value = r[k] || '';
      toast(t('common.saved'), 'ok');
    } catch (e) { toast(errMsg(e), 'bad'); }
  };
  const invoiceCard = h('div', { class: 'card stack' }, h('h2', {}, t('set.invoice')), h('div', { class: 'muted small' }, t('set.invoiceHelp')),
    h('h3', {}, t('set.bank')), h('div', { class: 'grid g3' }, lab(t('set.bankName'), inp('inv_bank_name', { dir: 'auto' })), lab(t('set.accName'), inp('inv_account_name', { dir: 'auto' })), lab(t('set.sortCode'), inp('inv_sort_code', { inputmode: 'numeric', placeholder: '00-00-00' })),
      lab(t('set.accNo'), inp('inv_account_no', { inputmode: 'numeric', placeholder: '00000000' })), lab('IBAN', inp('inv_iban'), t('set.optional')), lab('SWIFT / BIC', inp('inv_swift'), t('set.optional'))),
    h('label', { class: 'check' }, g.inv_show_bank, t('set.showBank')),
    lab(t('set.payMethod'), inp('inv_pay_method', { dir: 'auto', placeholder: t('set.payMethodPh') })),
    h('div', { class: 'grid g2' }, lab(t('set.invTerms'), area('inv_terms', 4, 1500), t('set.invTermsHint')), lab(t('set.invFooter'), area('inv_footer', 4, 600), t('set.invFooterHint'))),
    h('div', {}, btn(t('set.saveInvoice'), { kind: 'primary', icon: 'check', onclick: saveInvoice })));

  const devCard = S.dev ? h('div', { class: 'card stack' }, h('h2', {}, t('set.devTools')), h('div', { class: 'muted' }, t('set.devHelp')),
    h('div', { class: 'row' },
      btn(t('dev.runCron'), { icon: 'refresh', onclick: async () => { try { const r = await api.post('/dev/run-cron'); toast(t('set.cronResult', { a: r.expired.length, b: r.expiring_warned.length, c: r.overdue.length }) + (r.batch_alerts ? ' · ' + t('set.batchAlerts', { n: r.batch_alerts.length }) : ''), 'ok'); ctx.refreshBadge(); } catch (e) { toast(errMsg(e), 'bad'); } } }),
      btn(t('set.reset'), { kind: 'danger', icon: 'trash', onclick: async () => { if (!await confirmBox(t('set.resetConfirm'), { danger: true })) return; try { await api.post('/dev/reset'); location.hash = ''; location.reload(); } catch (e) { toast(errMsg(e), 'bad'); } } }))) : null;

  view.append(h('div', { class: 'stack' },
    h('div', { class: 'card stack' }, h('h2', {}, t('set.rules')),
      h('div', { class: 'grid g3' }, fld('hold', t('set.holdDays'), num('reservation_hold_days', 1, 60, 'hold'), t('set.holdHelp')),
        fld('warn', t('set.warnHours'), num('expiry_warning_hours', 1, 240)), fld('terms', t('set.terms'), num('invoice_terms_days', 0, 365)),
        fld('exp', t('set.expiryDays'), num('expiry_alert_days', 1, 365)), fld('mm', t('set.minMargin'), num('min_margin_pct', 0, 90))),
      h('label', { class: 'check' }, f.expc, t('set.expCustomers')), h('div', { class: 'muted small' }, t('set.expCustomersHelp')),
      h('label', { class: 'check' }, f.vat, t('set.vat')), h('div', { class: 'muted small' }, t('set.vatHelp'))),
    h('div', { class: 'card stack' }, h('h2', {}, t('set.company')),
      h('div', { class: 'grid g2' }, fld('name', t('acc.business'), h('input', { value: s.company_name })), fld('addr', t('acc.address'), h('input', { value: s.company_address, dir: 'ltr' })),
        fld('phone', t('acc.phone'), h('input', { value: s.company_phone, dir: 'ltr' })), fld('vatno', t('set.vatNo'), h('input', { value: s.company_vat_no || '', dir: 'ltr' })))),
    h('div', {}, btn(t('common.save'), { kind: 'primary', icon: 'check', onclick: save })), invoiceCard, devCard));
}
