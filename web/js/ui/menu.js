import { h } from '../core/dom.js';
let cur, from;
export function close() { cur?.remove(); cur = from = null; }
// Kutuyu düğmenin altına koyar. Dışına tıklanınca, pencere odağı gidince ve Escape ile kapanır; düğmeye ikinci kez basmak da kapatır.
export function kutu(at, m) {
  if (cur && from === at) return close();
  close(); cur = m; from = at; document.body.append(m);
  const r = at.getBoundingClientRect(), b = m.getBoundingClientRect();
  m.style.left = Math.max(4, Math.min(r.left, innerWidth - b.width - 6)) + 'px';
  m.style.top = (r.bottom + b.height > innerHeight - 6 ? Math.max(4, r.top - b.height) : r.bottom + 1) + 'px';
  m.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close(); at.focus?.(); } });
  return m;
}
// items: {head} | {sep} | {label, code, hint, on, run}
export function menu(at, items) {
  const m = kutu(at, h('div', { class: 'mn', role: 'menu' }, items.filter(Boolean).map(q => q.sep ? h('hr') : q.head ? h('div', { class: 'mh' }, q.head) : h('button', { role: 'menuitem', onclick: () => { close(); q.run(); } }, q.code ? h('b', null, q.code) : null, q.sub ? h('span', null, q.label, h('small', null, q.sub)) : q.label, q.on ? h('i', null, '●') : q.hint ? h('i', null, q.hint) : null))));
  if (!m) return;
  m.querySelector('button')?.focus();
  m.addEventListener('keydown', e => { const xs = [...m.querySelectorAll('button')], i = xs.indexOf(document.activeElement); if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); xs[(i + (e.key === 'ArrowDown' ? 1 : -1) + xs.length) % xs.length].focus(); } });
}
addEventListener('pointerdown', e => { if (cur && !cur.contains(e.target) && !from.contains(e.target)) setTimeout(close); }, true);
addEventListener('blur', close);
