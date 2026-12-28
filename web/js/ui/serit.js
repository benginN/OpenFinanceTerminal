// Üst şerit: kullanıcının seçtiği semboller, seçtiği sırayla. Dururken yalnız tam sığanlar görünür, yarım öğe çizilmez; hız seçilirse yazı sola akar.
import { $, h, clear, debounce } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { get, on } from '../core/net.js';
import { differs } from './tercih.js';

const HIZ = [0, 25, 50, 90];            // saniyede piksel
const az = matchMedia('(prefers-reduced-motion:reduce)');

export function ribbon(app) {
  const box = $('#ribbon'); let qs = [], was = '';
  const pace = () => az.matches ? 0 : HIZ[app.settings.ribbon_speed] || 0;
  const fill = (b, q) => { b.dataset.tip = `${q.name || q.code} · ${F.dt(q.ts)}`; clear(b).append(h('b', null, q.kisa && q.kisa.length <= 14 ? q.kisa : q.code), ...(q.sym.startsWith('RT:') ? [F.pct(q.px, 2), h('span', { class: F.tone(q.chg * 100, 'bp') }, F.f(q.chg * 100, 'bp'))] : [F.px(q.px, q.dec), h('span', { class: F.tone(q.pct, 'pct') }, F.pct(q.pct, 2, true))])); return b; };
  const one = q => fill(h('button', { class: 'rb', 'data-s': q.sym, onclick: () => app.exec(q.sym + ' GP') }), q);
  // Sığmayan öğe alt satıra düşer ve görünmez olur. Gizli olduğu için klavye de oraya uğramaz.
  function fit() {
    const w = box.clientWidth; if (!w) return;
    const rt = box.querySelector('.rt');
    if (rt) { box.style.setProperty('--w', w + 'px'); rt.style.animationDuration = Math.max(5, rt.firstChild.offsetWidth / pace()) + 's'; return; }
    const xs = [...box.children], top = xs[0]?.offsetTop;
    for (const b of xs) b.style.visibility = b.offsetTop > top || b.offsetWidth > w ? 'hidden' : '';
  }
  function draw() {
    const v = app.settings.ribbon_on === false ? [] : qs, k = pace(), now = (k ? 'ak ' : '') + v.map(q => q.sym).join();
    if (now === was) { for (const q of v) for (const b of box.querySelectorAll('.rb')) if (b.dataset.s === q.sym) fill(b, q); return fit(); }          // yalnız sayılar değişti: akan yazı başa dönmesin
    was = now; clear(box).classList.toggle('ak', !!k && v.length > 0); box.scrollLeft = 0;
    if (k && v.length) box.append(h('div', { class: 'rt' }, h('div', null, v.map(one)), h('div', { 'aria-hidden': 'true', inert: true }, v.map(one)))); else box.append(...v.map(one));
    fit();
  }
  const load = debounce(() => get('ribbon').then(r => { qs = r.q.filter(q => q.px != null); draw(); }).catch(() => {}), 400);
  new ResizeObserver(fit).observe(box); document.fonts?.ready.then(fit); az.addEventListener?.('change', draw);
  box.addEventListener('focusout', () => { box.scrollLeft = 0; });
  load(); on('quotes', load);
  on('ayar', d => { if (differs(d, 'ribbon') || differs(d, 'ribbon_on')) load(); draw(); });
  return { load, draw };
}
