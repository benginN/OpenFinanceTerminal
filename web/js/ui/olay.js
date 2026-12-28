// Fiyat grafiğindeki olay işaretleri: temettü, sermaye, bilanço, endeks, sert gün, kendi işlemin. Harfi, kalabalıkta toplanması, ipucu, menüsü ve hangi türün açık olduğu
// burada; bütün fiyat grafikleri ile GP aynısını kullanır. Olay: {d gün, k tür, t metin, cmd tıklayınca açılan ekran, y yön (sert günde 1 ya da −1)} (bt/fn/_olay.py)
import { h, s, rove } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act } from '../core/net.js';
import * as tip from './tip.js';
import { menu } from './menu.js';
import { t2n } from './olcer.js';
import { tt } from '../core/dil.js';

// Harf, türün seçili dildeki adının ilk harfidir: T temettü, D dividend
const AD = { B: tt('Bilanço açıklaması'), T: tt('Temettü günü'), S: tt('Sermaye işlemi ya da bölünme'), E: tt('Endeks değişikliği'), X: tt('Sert gün'), I: tt('Kendi işlemin') };
const NE = { B: tt('Tıkla: sonuçlar'), T: tt('Tıkla: temettü geçmişi'), S: tt('Tıkla: sermaye işlemleri'), E: tt('Tıkla: duyuru'), X: tt('Tıkla: o gün ne oldu?'), I: tt('Tıkla: işlemlerin') };
const im = e => e.k === 'X' || e.k === 'I' ? (e.y < 0 ? '▼' : '▲') : (AD[e.k] || e.k)[0].toUpperCase(), ton = e => e.k === 'X' ? (e.y < 0 ? 'var(--down)' : 'var(--up)') : e.k === 'I' ? 'var(--accent)' : 'var(--ink)';

const imi = e => h('em', { style: { color: ton(e) } }, im(e));

let KAPALI = null;
const kapali = o => KAPALI ??= new Set(o.kapali || []);
// Açık türlerin olayları; grafikte olay yoksa ya da hepsi kapalıysa null
export function acik(o) {
  if (!o?.v?.length) return null;
  const q = o.v.filter(e => !kapali(o).has(e.k)).map(e => ({ ...e, n: t2n(e.d) }));
  return q.length ? q : null;
}
export const turler = o => Object.keys(AD).filter(k => o.v.some(e => e.k === k));
export function dugme(o, ciz, cls) {
  return h('button', { class: cls || null, 'aria-haspopup': 'menu', 'data-tip': tt('Grafikte işaretlenen olaylar; türüne göre açıp kapat'), onclick: e => menu(e.currentTarget, turler(o).map(k => ({
    label: [imi(o.v.find(q => q.k === k)), AD[k]], on: !kapali(o).has(k), run: () => { kapali(o).has(k) ? KAPALI.delete(k) : KAPALI.add(k); ciz(); act('olaytur', { kapali: [...KAPALI] }).catch(() => {}); } }))) }, tt('Olaylar'));
}

// Yan yana düşen işaretler tek hapta toplanır; hapta içindeki türlerin harfleri yazar. Dönen: [{x, w, v: [olaylar], g: [[harf, renk]]}]
export function kumele(xs, sx) {
  const yap = (x, v) => { const g = []; for (const e of v) if (!g.some(q => q[0] === im(e))) g.push([im(e), ton(e)]); g.sort((a, b) => /[▲▼]/.test(a[0]) - /[▲▼]/.test(b[0])); return { x, v, g, w: Math.max(16, g.length * 7 + 8) }; };
  const G = xs.slice().sort((a, b) => a.n - b.n).map(e => yap(sx(e.n), [e]));
  for (;;) {
    let j = -1, m = 1; for (let i = 1; i < G.length; i++) { const f = G[i].x - G[i - 1].x - (G[i].w + G[i - 1].w) / 2; if (f < m) { m = f; j = i; } }
    if (j < 0) return G;
    const a = G[j - 1], b = G[j]; G.splice(j - 1, 2, yap((a.x * a.v.length + b.x * b.v.length) / (a.v.length + b.v.length), [...a.v, ...b.v]));
  }
}
const gunler = v => v[0].d === v[v.length - 1].d ? F.dayLong(v[0].d) : `${F.date(v[0].d)} → ${F.date(v[v.length - 1].d)}`;
export function kutu(v) {
  const n = 9;
  return h('div', { class: 'olk' }, h('div', { class: 'h' }, gunler(v)), v.slice(0, n).map(e => h('div', null, h('em', { style: { color: ton(e) } }, im(e)), h('span', null, e.t), v.length > 1 ? h('small', null, F.short(e.d)) : null)),
    v.length > n ? h('p', null, tt`${v.length - n} olay daha`) : null, v.length > 1 ? h('p', null, tt('Tıkla: listesi')) : v[0].cmd ? h('p', null, NE[v[0].k]) : null);
}
// Tek olay kendi ekranını, topluluk listesini açar
export function sec(at, v, bk) {
  tip.hide(); if (v.length === 1) { if (v[0].cmd) bk.open(v[0].cmd); return; }
  menu(at, [{ head: gunler(v) }, ...v.slice(-14).reverse().map(e => ({ label: [imi(e), e.t], sub: F.date(e.d), run: () => e.cmd && bk.open(e.cmd) }))]);
}
// Paylaşılan resimde ipucu yoktur; harflerin anahtarı altına yazılır
export const anahtar = im => Object.keys(AD).filter(k => k !== 'I' && im.some(t => k === 'X' ? /[▲▼]/.test(t) : t === AD[k][0].toUpperCase())).map(k => `${k === 'X' ? '▲▼' : AD[k][0].toUpperCase()} ${AD[k]}`).join(' · ');
export const oku = v => v.map(e => `${F.date(e.d)}: ${e.t}`).join('; ');

// SVG grafiğin altındaki olay şeridi. gun(n): imleci o güne koyar
export function ciz(g, xs, { sx, y, bk, gun, off }) {
  const kat = s('g', { class: 'ols' });
  for (const { x, w, v, g: im_ } of kumele(xs, sx)) {
    const e = s('g', { class: 'oi', role: 'button', tabindex: -1, 'aria-label': oku(v) }, s('rect', { x: x - Math.max(24, w) / 2, y: y - 12, width: Math.max(24, w), height: 24, fill: 'transparent' }), s('rect', { class: 'ohap', x: x - w / 2, y: y - 8, width: w, height: 16, rx: 8 }));
    im_.forEach(([t, c], i) => { const q = s('text', { x: x + (i - (im_.length - 1) / 2) * 7, y: y + 4, 'text-anchor': 'middle', style: `fill:${c}` }); q.textContent = t; e.append(q); });
    const ac = (cx, cy) => { gun(v[v.length - 1].n); tip.show(cx, cy, kutu(v)); };
    e.addEventListener('pointermove', m => ac(m.clientX, m.clientY)); e.addEventListener('pointerleave', off); e.addEventListener('click', () => sec(e, v, bk));
    e.addEventListener('focus', () => { if (!e.matches(':focus-visible')) return; const r = e.getBoundingClientRect(); ac(r.left, r.bottom); }); e.addEventListener('blur', off);
    kat.append(e);
  }
  g.append(kat); rove(kat, 'g.oi');
}
