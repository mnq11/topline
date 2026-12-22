// Product picture for the quick view: move the pointer over it to zoom in (tap to zoom on touch screens).
import { h, CAT_EMOJI } from './ui.js';
import { t } from './i18n.js';

export function bigPicture(p) {
  const img = p.image ? h('img', { src: p.image, alt: p.name, draggable: 'false' }) : null;
  const box = h('div', { class: 'bigpic zoompic' }, img || (CAT_EMOJI[p.category] || '\u{1F4E6}'));
  if (!img) return box;
  box.append(h('span', { class: 'zhint', 'aria-hidden': 'true' }, t('v.zoomhint')));
  const origin = e => { const r = img.getBoundingClientRect(); img.style.transformOrigin = ((e.clientX - r.left) / r.width * 100).toFixed(1) + '% ' + ((e.clientY - r.top) / r.height * 100).toFixed(1) + '%'; };
  box.addEventListener('pointermove', e => { if (e.pointerType === 'mouse') { origin(e); box.classList.add('zoomed'); } });
  box.addEventListener('pointerleave', () => box.classList.remove('zoomed'));
  box.addEventListener('click', e => { if (e.pointerType === 'mouse') return; origin(e); box.classList.toggle('zoomed'); });
  return box;
}
