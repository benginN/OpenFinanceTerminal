// Yatay ekseni tarih olmayan çizgi grafik: verim eğrisi, vade yapısı, oynaklık gülümsemesi, kazanç eğrisi.
// data: {title, note, h, x: {label, f}, y: {label, f}, lines: [{n, p: [[x, y]…], c, dash, fill}], pts: [{x, y, l, n, g, cmd}], groups: [ad…], refs: [[y, ad]], vrefs: [[x, ad]]}
import { h, s, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import * as tip from '../ui/tip.js';
import { color, labels, names, nice } from '../ui/charts.js';
import { saveCsv } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

const fin = v => typeof v === 'number' && isFinite(v);
const txt = (x, y, t, a = {}) => { const e = s('text', { x, y, ...a }); e.textContent = t; return e; };
const width = t => t.length * 6.65;
const HALO = 'paint-order:stroke;stroke:var(--panel);stroke-width:4px';
// Gruplar renk kadar biçimle de ayrılır
const mark = (g, x, y, r) => [`M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`, `M${x} ${y - r * 1.25}L${x + r * 1.25} ${y}L${x} ${y + r * 1.25}L${x - r * 1.25} ${y}Z`, `M${x - r * .9} ${y - r * .9}h${r * 1.8}v${r * 1.8}h${-r * 1.8}Z`, `M${x} ${y - r * 1.2}L${x + r * 1.15} ${y + r * .9}H${x - r * 1.15}Z`][g % 4];
// Kesik noktalar arasında doğrusal değer
export function at(p, x) {
  if (!p.length || x < p[0][0] || x > p[p.length - 1][0]) return null;
  let l = 0, r = p.length - 1; while (l < r) { const m = l + r >> 1; if (p[m][0] < x) l = m + 1; else r = m; }
  if (p[l][0] === x || !l) return p[l][1];
  const [a, u] = p[l - 1], [b, v] = p[l]; return u + (v - u) * (x - a) / (b - a);
}

export function xy(b, bk) {
  const st = (bk.states ||= {})['xy:' + (b.title || '')] ||= { off: {} }, H = b.h || 290, G = b.groups || [];
  const L = (b.lines || []).map((q, i) => ({ ...q, i, col: color(q.c, i), p: q.p.filter(p => fin(p[0]) && fin(p[1])) })).filter(q => q.p.length), P = (b.pts || []).filter(p => fin(p.x) && fin(p.y));
  const root = h('div'), bar = h('div', { class: 'cl' }), el = h('div', { class: 'ch', style: { height: H + 'px' } });
  if (!L.length && !P.length) return h('div', { class: 'er' }, tt('Veri yok'));
  const base = L.length, gcol = g => color(null, (b.gcol?.[g] ?? base + g + 1) - 1);
  let w = 0;
  const draw = () => {
    const on = L.filter(q => !st.off[q.n]), pp = P.filter(p => !st.off['g' + (p.g || 0)]);
    const g = s('svg', { width: w, height: H, role: 'img', 'aria-label': b.title || '', tabindex: 0 }), xs = [...on.flatMap(q => q.p.map(p => p[0])), ...pp.map(p => p.x)], ys = [...on.flatMap(q => q.p.map(p => p[1])), ...pp.map(p => p.y), ...(b.refs || []).map(r => r[0])].filter(fin);
    if (!xs.length) { g.append(txt(w / 2, H / 2, tt('Bütün seriler kapalı'), { 'text-anchor': 'middle' })); return g; }
    let xa = Math.min(...xs), xz = Math.max(...xs), ya = Math.min(...ys), yz = Math.max(...ys);
    const px = (xz - xa) * .03 || 1, py = (yz - ya) * .08 || Math.abs(yz) * .05 || 1; xa = b.x0 != null ? Math.min(b.x0, xa) : xa - px; xz += px; ya -= py; yz += py;
    const MT = 18, MB = 34, HH = H - MT - MB, ty = nice(ya, yz, Math.max(2, Math.floor(HH / 42))), ly = labels(ty, b.y.f), ML = Math.max(...ly.map(width), 20) + 10, W = w - ML - 10, tx = nice(xa, xz, Math.max(2, Math.floor(W / 76))), lx = labels(tx, b.x.f);
    const sx = v => ML + (v - xa) / (xz - xa) * W, sy = v => MT + (1 - (v - ya) / (yz - ya)) * HH, id = 'k' + Math.random().toString(36).slice(2);
    g.append(s('clipPath', { id }, s('rect', { x: ML, y: MT, width: W, height: HH })));
    ty.ticks.forEach((v, i) => { const y = Math.round(sy(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: v === 0 ? 'var(--line2)' : 'var(--grid)' }), txt(ML - 6, y + 3.5, ly[i], { 'text-anchor': 'end' })); });
    for (const [i, v] of tx.ticks.entries()) { const x = Math.round(sx(v)) + .5; g.append(s('line', { x1: x, x2: x, y1: MT, y2: MT + HH, stroke: 'var(--grid)' }), txt(x, MT + HH + 14, lx[i], { 'text-anchor': 'middle' })); }
    g.append(txt(ML + W, H - 4, b.x.label + ' →', { 'text-anchor': 'end' }), txt(2, 10, '↑ ' + b.y.label));
    const inn = s('g', { 'clip-path': `url(#${id})` }); g.append(inn);
    for (const q of on) if (q.fill && ya < 0 && yz > 0) {          // kazanç eğrisi: sıfırın üstü ve altı ayrı renkte
      const y0 = sy(0), d = q.p.map((c, i) => (i ? 'L' : 'M') + sx(c[0]).toFixed(1) + ' ' + sy(c[1]).toFixed(1)).join('') + `L${sx(q.p[q.p.length - 1][0]).toFixed(1)} ${y0}L${sx(q.p[0][0]).toFixed(1)} ${y0}Z`;
      for (const [k, y, hh] of [['up', MT, y0 - MT], ['down', y0, MT + HH - y0]]) { const c = id + k; g.append(s('clipPath', { id: c }, s('rect', { x: ML, y, width: W, height: Math.max(0, hh) }))); inn.append(s('path', { d, fill: `var(--${k})`, opacity: .13, 'clip-path': `url(#${c})` })); }
    }
    for (const r of b.refs || []) if (fin(r[0])) inn.append(s('line', { x1: ML, x2: ML + W, y1: sy(r[0]), y2: sy(r[0]), stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }), txt(ML + 5, sy(r[0]) - 5, `${r[1]} ${F.f(r[0], b.y.f)}`, { style: HALO }));
    let vy = MT + 11;
    for (const r of b.vrefs || []) if (fin(r[0]) && r[0] >= xa && r[0] <= xz) { const x = sx(r[0]), rt = x > ML + W - width(r[1]) - 8; inn.append(s('line', { x1: x, x2: x, y1: MT, y2: MT + HH, stroke: r[2] ? color(r[2]) : 'var(--ink3)', 'stroke-width': 1.5, 'stroke-dasharray': '3 3' }), txt(x + (rt ? -5 : 5), vy, r[1], { style: HALO, 'text-anchor': rt ? 'end' : 'start' })); vy += 13; }
    for (const q of on) {
      inn.append(s('path', { d: q.p.map((c, i) => (i ? 'L' : 'M') + sx(c[0]).toFixed(1) + ' ' + sy(c[1]).toFixed(1)).join(''), fill: 'none', stroke: q.col, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-dasharray': q.dash ? '5 4' : null }));
      if (q.p.length <= 40 && !q.smooth) for (const c of q.p) inn.append(s('circle', { cx: sx(c[0]), cy: sy(c[1]), r: 3, fill: q.col, stroke: 'var(--panel)', 'stroke-width': 1 }));
    }
    for (const p of pp) inn.append(s('path', { d: mark(p.g || 0, sx(p.x), sy(p.y), p.r || 4.5), fill: gcol(p.g || 0), stroke: 'var(--panel)', 'stroke-width': 1.5 }));
    names(g, pp, sx, sy, [ML, MT, ML + W, MT + HH], [], w > 520 || pp.length <= 12);          // dar ekranda bağ çizgili adlar birbirine karışır; noktaya dokununca adı ipucunda yazar
    const vl = s('line', { y1: MT, y2: MT + HH, stroke: 'var(--ink3)', visibility: 'hidden' }), dots = on.map(q => s('circle', { r: 4, fill: q.col, stroke: 'var(--panel)', 'stroke-width': 2, visibility: 'hidden' })), ring = s('circle', { r: 7.5, fill: 'none', stroke: 'var(--ink)', 'stroke-width': 1.5, visibility: 'hidden' });
    g.append(vl, ...dots, ring);
    let cur = null;
    const off = () => { for (const e of [vl, ring, ...dots]) e.setAttribute('visibility', 'hidden'); cur = null; tip.hide(); };
    const show = (x, cx, cy) => {
      if (x < xa || x > xz) return off();
      const r = []; ring.setAttribute('visibility', 'hidden');
      on.forEach((q, i) => { const v = at(q.p, x); dots[i].setAttribute('visibility', v == null ? 'hidden' : 'visible'); if (v != null) { dots[i].setAttribute('cx', sx(x)); dots[i].setAttribute('cy', sy(v)); r.push({ name: q.n, value: F.f(v, q.f || b.y.f), color: q.col }); } });
      vl.setAttribute('visibility', 'visible'); vl.setAttribute('x1', sx(x)); vl.setAttribute('x2', sx(x));
      tip.show(cx, cy, tip.rows(`${b.x.label} ${F.f(x, b.x.f)}`, r));
    };
    let kx = null;
    g.addEventListener('pointermove', e => {
      const bx = g.getBoundingClientRect(), mx = e.clientX - bx.left, my = e.clientY - bx.top; let m = 22 ** 2; cur = null;
      for (const p of pp) { const d = (sx(p.x) - mx) ** 2 + (sy(p.y) - my) ** 2; if (d < m) { m = d; cur = p; } }
      g.style.cursor = cur?.cmd ? 'pointer' : '';
      if (cur) {
        const c = cur; for (const q of [vl, ...dots]) q.setAttribute('visibility', 'hidden');
        ring.setAttribute('visibility', 'visible'); ring.setAttribute('cx', sx(c.x)); ring.setAttribute('cy', sy(c.y));
        return tip.show(e.clientX, e.clientY, tip.rows([c.l, c.n].filter(Boolean).join(' · '), [{ name: b.x.label, value: F.f(c.x, b.x.f) }, { name: b.y.label, value: F.f(c.y, b.y.f) }, ...(c.t || []).map(([k, v]) => ({ name: k, value: v }))]));
      }
      if (on.length) show(xa + (mx - ML) / W * (xz - xa), e.clientX, e.clientY); else off();
    });
    g.addEventListener('pointerleave', off); g.addEventListener('blur', off);
    g.addEventListener('click', () => { if (cur?.cmd) bk.open(cur.cmd); });
    g.addEventListener('keydown', e => { const k = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (!k || !on.length) return; e.preventDefault(); e.stopPropagation(); kx = Math.max(xa, Math.min(xz, (kx ?? (xa + xz) / 2) + k * (xz - xa) / 40)); const bx = g.getBoundingClientRect(); show(kx, bx.left + sx(kx), bx.top + MT + 20); });
    return g;
  };
  const paint = () => { if (w) { tip.hide(); clear(el).append(draw()); } };
  const legend = () => {
    clear(bar);
    const bt = (k, n, ic) => h('button', { 'aria-pressed': String(!st.off[k]), onclick: () => { st.off[k] = !st.off[k]; legend(); paint(); } }, ic, n);
    if (L.length + G.length > 1) {
      for (const q of L) bar.append(bt(q.n, q.n, h('i', { style: { background: q.dash ? `repeating-linear-gradient(90deg,${q.col} 0 4px,transparent 4px 7px)` : q.col } })));
      G.forEach((n, i) => { if (P.some(p => (p.g || 0) === i)) bar.append(bt('g' + i, n, s('svg', { width: 11, height: 11, viewBox: '0 0 11 11' }, s('path', { d: mark(i, 5.5, 5.5, 4), fill: gcol(i) })))); });
    }
    bar.hidden = !bar.childNodes.length;
  };
  new ResizeObserver(() => { const n = Math.round(el.clientWidth); if (el.isConnected && n && n !== w) { w = n; paint(); } }).observe(el);
  legend(); root.append(bar, el);
  return root;
}

function csv(b) {
  const L = b.lines || [], P = b.pts || [], X = [...new Set(L.flatMap(q => q.p.map(p => p[0])))].sort((p, q) => p - q);
  const head = [b.x.label, ...L.map(q => q.n), ...(P.length ? [tt('Nokta'), b.y.label] : [])];
  return [head, [...X.map(x => [x, ...L.map(q => at(q.p, x))]), ...P.map(p => [p.x, ...L.map(() => null), [p.l, p.n].filter(Boolean).join(' '), p.y])]];
}
export function mount(el, data, bk) {
  el.append(h('h3', null, data.title || '', data.sub ? h('small', null, data.sub) : null, h('span', { class: 'sp0' }), h('button', { onclick: () => saveCsv(data.title || tt('grafik'), ...csv(data)) }, 'CSV')), xy(data, bk));
  if (data.note) el.append(h('p', { class: 'bn' }, data.note));
  return {};
}
