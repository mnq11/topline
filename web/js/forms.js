// Small shared form helper used by the newer pages: one modal, typed fields, one save handler.
import { t } from './i18n.js';
import { errMsg } from './api.js';
import { h, btn, modal, toast, poundsToPence, penceToPounds } from './ui.js';

/* fields: [{ key, label, type: text|number|money|date|time|select|textarea|checkbox, value, options:[{value,label}], placeholder, hint, required, span }]
   money: shown in pounds, sent as pence. number: sent as Number or null. select: '' -> null. onSave(values) may throw. */
export function formModal({ title, intro, fields, onSave, saveLabel, wide, extra }) {
  const els = {};
  const rows = fields.map(f => {
    let el;
    if (f.type === 'select') el = h('select', {}, h('option', { value: '' }, f.placeholder || '—'), (f.options || []).map(o => h('option', { value: o.value, selected: String(o.value) === String(f.value ?? '') }, o.label)));
    else if (f.type === 'textarea') el = h('textarea', { rows: 3, placeholder: f.placeholder || '' }, f.value || '');
    else if (f.type === 'checkbox') el = h('input', { type: 'checkbox', checked: !!f.value });
    else if (f.type === 'money') el = h('input', { type: 'number', step: '0.01', min: '0', dir: 'ltr', value: f.value != null && f.value !== '' ? penceToPounds(f.value) : '', placeholder: f.placeholder || '' });
    else if (f.type === 'number') el = h('input', { type: 'number', step: f.step || '1', min: f.min ?? '0', dir: 'ltr', value: f.value ?? '', placeholder: f.placeholder || '' });
    else el = h('input', { type: f.type || 'text', dir: ['date', 'time'].includes(f.type) ? 'ltr' : null, value: f.value ?? '', placeholder: f.placeholder || '', required: !!f.required });
    els[f.key] = el;
    if (f.type === 'checkbox') return h('label', { class: 'check', style: f.span ? { gridColumn: '1 / -1' } : {} }, el, f.label);
    return h('label', { class: 'f', style: f.span ? { gridColumn: '1 / -1' } : {} }, f.label, el, f.hint ? h('span', { class: 'hint' }, f.hint) : null);
  });
  const read = () => Object.fromEntries(fields.map(f => {
    const el = els[f.key];
    if (f.type === 'checkbox') return [f.key, el.checked];
    const v = el.value.trim();
    if (f.type === 'money') return [f.key, v === '' ? null : poundsToPence(v)];
    if (f.type === 'number') return [f.key, v === '' ? null : Number(v)];
    return [f.key, v === '' ? null : v];
  }));
  modal({
    title, wide,
    body: h('div', { class: 'stack' }, intro ? h('div', { class: 'muted' }, intro) : null, h('div', { class: 'grid g2' }, rows), extra || null),
    footer: close => [btn(t('common.cancel'), { onclick: close }), btn(saveLabel || t('common.save'), {
      kind: 'primary', onclick: async () => {
        try { await onSave(read()); close(); } catch (e) { toast(errMsg(e), 'bad'); }
      },
    })],
  });
}
