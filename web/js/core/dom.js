// Küçük DOM yardımcıları. Metin her zaman textContent ile yazılır; dışarıdan gelen hiçbir metin HTML olarak yorumlanmaz.
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];

export function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  set(e, attrs);
  add(e, kids);
  return e;
}
const NS = 'http://www.w3.org/2000/svg';
export function s(tag, attrs, ...kids) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs || {}) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
  add(e, kids);
  return e;
}
function set(e, a) {
  for (const k in a || {}) {
    const v = a[k];
    if (v == null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'class') e.className = v;
    else if (k === 'style' && typeof v === 'object') for (const p in v) e.style.setProperty(p, v[p]);
    else if (k === 'value' || k === 'checked' || k === 'disabled' || k === 'selected') e[k] = v;
    else e.setAttribute(k, v === true ? '' : v);
  }
}
export function add(e, kids) {
  for (const k of kids.flat(3)) if (k != null && k !== false) e.append(k.nodeType ? k : String(k));
  return e;
}
export const clear = e => { e.replaceChildren(); return e; };
export const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
// Çok öğeli çizimde tek Tab durağı: oklar o yöndeki en yakın öğeye geçer, Enter tıklar. Dönen işlev, öğeler yeniden çizilince çağrılır.
export function rove(root, sel) {
  const all = () => [...root.querySelectorAll(sel)], reset = () => all().forEach((e, i) => { e.tabIndex = i ? -1 : 0; });
  root.addEventListener('keydown', e => {
    const c = e.target.closest?.(sel); if (!c) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); c.click(); return; }
    const D = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[e.key]; if (!D) return;
    const mid = q => { const r = q.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }, [x, y] = mid(c); let best, m = Infinity;
    for (const q of all()) { const [a, b] = mid(q), f = (a - x) * D[0] + (b - y) * D[1], s = Math.abs((a - x) * D[1]) + Math.abs((b - y) * D[0]); if (f > 2 && f + 2 * s < m) { m = f + 2 * s; best = q; } }
    e.preventDefault(); if (best) { c.tabIndex = -1; best.tabIndex = 0; best.focus(); best.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
  });
  reset(); return reset;
}
export function debounce(f, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => f(...a), ms); }; }
export function icon(p) { return s('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true' }, s('path', { d: p })); }
export const IC = {
  dots: 'M3 8h.01M8 8h.01M13 8h.01',
  close: 'M4 4l8 8M12 4l-8 8', splith: 'M2 3h12v10H2zM8 3v10', splitv: 'M2 3h12v10H2zM2 8h12', reload: 'M13 8a5 5 0 1 1-1.6-3.7M13 2v3h-3', print: 'M4 6V2h8v4M4 11H2V6h12v5h-2M4 9h8v5H4z', menu: 'M3 4h10M3 8h10M3 12h10',
  max: 'M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3', back: 'M10 3L5 8l5 5', fwd: 'M6 3l5 5-5 5', csv: 'M8 2v8M5 7l3 3 3-3M3 13h10',
};
