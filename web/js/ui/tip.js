// Tek ipucu katmanı: grafikler, hücre açıklamaları ve kısaltmalar hep bunu kullanır.
import { h, clear } from '../core/dom.js';
let el;
const box = () => el || (el = document.body.appendChild(h('div', { id: 'tip', hidden: true })));
export function show(x, y, content) {
  const b = clear(box());
  if (typeof content === 'string') b.textContent = content; else b.append(content);
  b.hidden = false;
  const r = b.getBoundingClientRect(), W = innerWidth, H = innerHeight;
  let l = x + 16, t = y + 14;
  if (l + r.width > W - 6) l = Math.max(6, x - r.width - 14);
  if (t + r.height > H - 6) t = Math.max(6, y - r.height - 12);
  b.style.transform = `translate(${Math.round(l)}px,${Math.round(t)}px)`;
}
export const hide = () => { if (el) el.hidden = true; };
// rows: [{name, value, color}]
export function rows(head, list) {
  return h('div', null, head ? h('div', { class: 'h' }, head) : null,
    list.map(r => h('div', { class: 'r' }, r.color ? h('i', { style: { background: r.color } }) : null, h('span', null, r.name), h('b', { class: r.tone || '' }, r.value))));
}
// data-tip taşıyan her öğe için üzerine gelme ve klavye odağı
export function install() {
  const f = e => { const t = e.target.closest?.('[data-tip]'); if (!t) return; const r = t.getBoundingClientRect(); show(e.clientX || r.left, e.clientY || r.bottom - 10, t.dataset.tip); };
  document.addEventListener('pointerover', f);
  document.addEventListener('focusin', e => { if (e.target.matches(':focus-visible')) f(e); });          // yalnız klavyede: dokunulan düğmenin ipucu ekranda asılı kalmasın
  document.addEventListener('pointerout', e => { if (e.target.closest?.('[data-tip]')) hide(); });
  document.addEventListener('focusout', hide);
  document.addEventListener('scroll', hide, true);
}
