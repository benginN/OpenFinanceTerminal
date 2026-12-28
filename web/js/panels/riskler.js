// Monte Carlo bant grafiği. İç bant sonuçların yarısını, dış bant yüzde 90'ını kapsar; çizgi medyandır.
// data: { title, note, d: [gün], q: {5, 25, 50, 75, 95: [ay ay değer]}, paid: [], safe: [], loss: [], gone: [], target }
import { h, s, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import * as tip from '../ui/tip.js';
import { labels, nice } from '../ui/charts.js';
import { tt } from '../core/dil.js';

const COL = 'var(--s1)', SAFE = 'var(--s3)', H = 330, MT = 10, MB = 20, ML = 6;
const txt = (x, y, t, a = {}) => { const e = s('text', { x, y, ...a }); e.textContent = t; return e; };
const width = t => t.length * 6.65;

function logTicks(lo, hi) {
  const out = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) for (const m of [1, 2, 5]) { const v = m * 10 ** e; if (v >= lo && v <= hi) out.push(v); }
  return out;
}

export function mount(el, data, bk) {
  const st = bk?.state || {}, n = data.d.length, q = data.q, box = h('div', { class: 'ch', style: { height: H + 'px' } });
  let w = 0;
  const lines = [data.paid, data.safe].filter(Boolean);
  const flip = h('button', { 'data-tip': tt('Eşit oranlı artışlar eşit yükseklikte görünür'), 'aria-pressed': 'false', onclick: () => { st.log = !st.log; paint(); } }, tt('Log'));
  const key = (style, t) => h('span', { style: { display: 'inline-flex', 'align-items': 'center', gap: '6px' } }, h('i', { class: style.bx ? 'bx' : '', style: { background: style.c, opacity: style.o || 1 } }), t);

  function draw(W0) {
    const log = !!st.log && Math.min(...q[5]) > 0;
    let lo = Math.min(...q[5], ...lines.flat()), hi = Math.max(...q[95], ...lines.flat());
    if (data.target) { lo = Math.min(lo, data.target); hi = Math.max(hi, data.target); }
    if (log) { lo = Math.max(lo, hi / 1e6); const p = (hi / lo) ** .03; lo /= p; hi *= p; } else { hi += (hi - lo) * .05; lo = lo > 0 && lo < hi * .4 ? 0 : lo - (hi - lo) * .05; }
    const tk = log ? { ticks: logTicks(lo, hi), step: 0 } : nice(lo, hi, Math.floor((H - MT - MB) / 46));
    if (log && tk.ticks.length < 3) tk.ticks = nice(lo, hi, 5).ticks.filter(v => v > 0);
    const lab = labels(tk, 'n0'), MR = Math.max(...lab.map(width), 30) + 10, W = W0 - ML - MR, HH = H - MT - MB;
    const sx = i => ML + i / (n - 1) * W, sy = v => MT + (log ? 1 - Math.log(Math.max(v, lo) / lo) / Math.log(hi / lo) : 1 - (v - lo) / (hi - lo)) * HH;
    const g = s('svg', { width: W0, height: H, role: 'img', 'aria-label': data.title, tabindex: 0 });
    tk.ticks.forEach((v, i) => { const y = Math.round(sy(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: v === 0 ? 'var(--line2)' : 'var(--grid)' }), txt(ML + W + 6, y + 3.5, lab[i])); });
    // yıl sınırları; kısa ufukta aylar
    const step = [1, 2, 3, 6, 12, 24, 36, 60].find(k => (n - 1) / k <= Math.max(2, W / 80)) || 120;
    for (let i = step; i < n; i += step) { const x = sx(i); if (x < ML + W - 12) g.append(txt(x, H - 5, step < 12 ? F.ym(data.d[i]) : String(Math.floor(data.d[i] / 1e4)), { 'text-anchor': 'middle' })); }
    const path = v => v.map((y, i) => (i ? 'L' : 'M') + sx(i).toFixed(1) + ' ' + sy(y).toFixed(1)).join('');
    const band = (a, b, o) => g.append(s('path', { d: path(b) + a.map((y, i) => [i, y]).reverse().map(([i, y]) => 'L' + sx(i).toFixed(1) + ' ' + sy(y).toFixed(1)).join('') + 'Z', fill: COL, opacity: o }));
    band(q[5], q[95], .14); band(q[25], q[75], .24);
    if (data.paid) g.append(s('path', { d: path(data.paid), fill: 'none', stroke: 'var(--ink3)', 'stroke-width': 1.5 }));
    if (data.safe) g.append(s('path', { d: path(data.safe), fill: 'none', stroke: SAFE, 'stroke-width': 2, 'stroke-dasharray': '5 4' }));
    g.append(s('path', { d: path(q[50]), fill: 'none', stroke: COL, 'stroke-width': 2 }), s('circle', { cx: sx(n - 1), cy: sy(q[50][n - 1]), r: 4, fill: COL, stroke: 'var(--panel)', 'stroke-width': 2 }));
    if (data.target) { const y = sy(data.target); g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }), txt(ML + 4, y - 4 > MT + 8 ? y - 4 : y + 13, tt`hedef ${F.num(data.target, 0)}`, { style: 'paint-order:stroke;stroke:var(--panel);stroke-width:4px' })); }
    const vl = s('line', { y1: MT, y2: MT + HH, stroke: 'var(--ink3)', visibility: 'hidden' }); g.append(vl);
    let at = n - 1;
    const go = (i, cx, cy) => {
      at = Math.max(0, Math.min(n - 1, i)); const x = sx(at), r = g.getBoundingClientRect(), v = k => F.num(q[k][at], 0);
      vl.setAttribute('x1', x); vl.setAttribute('x2', x); vl.setAttribute('visibility', 'visible');
      const rows = [{ name: tt('İyi durum (%95)'), value: v(95) }, { name: tt('Üst çeyrek'), value: v(75) }, { name: tt('Medyan'), value: v(50), color: COL }, { name: tt('Alt çeyrek'), value: v(25) }, { name: tt('Kötü durum (%5)'), value: v(5) }];
      if (data.safe) rows.push({ name: tt('Risksiz faizde'), value: F.num(data.safe[at], 0), color: SAFE });
      if (data.paid) rows.push({ name: tt('Yatırılan'), value: F.num(data.paid[at], 0), color: 'var(--ink3)' });
      if (data.loss) rows.push({ name: tt('Yatırılanın altında kalma'), value: F.pct(data.loss[at], 0) });
      if (data.gone) rows.push({ name: tt('Tükenmiş olma'), value: F.pct(data.gone[at], 0) });
      tip.show(cx ?? r.left + x, cy ?? r.top + MT + 20, tip.rows(at < 12 ? tt`${F.ym(data.d[at])} · ${at} ay sonra` : tt`${F.ym(data.d[at])} · ${F.num(at / 12, at % 12 ? 1 : 0)} yıl sonra`, rows));
    };
    const off = () => { vl.setAttribute('visibility', 'hidden'); tip.hide(); };
    g.addEventListener('pointermove', e => { const r = g.getBoundingClientRect(); go(Math.round((e.clientX - r.left - ML) / W * (n - 1)), e.clientX, e.clientY); });
    g.addEventListener('pointerleave', off); g.addEventListener('blur', off);
    g.addEventListener('keydown', e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); go(at + d * (e.shiftKey ? 12 : 1)); } });
    return g;
  }
  const paint = () => { if (!w) return; tip.hide(); flip.setAttribute('aria-pressed', String(!!st.log)); flip.style.color = st.log ? 'var(--accent)' : ''; clear(box).append(draw(w)); };
  const ro = new ResizeObserver(() => { const k = Math.round(box.clientWidth); if (k && k !== w) { w = k; paint(); } });
  el.append(h('h3', null, data.title, h('span', { class: 'sp0' }), flip),
    h('div', { class: 'cl' }, key({ c: COL }, tt('Medyan')), key({ c: COL, o: .45, bx: 1 }, tt('Sonuçların yarısı')), key({ c: COL, o: .2, bx: 1 }, tt("Sonuçların %90'ı")), data.safe ? key({ c: SAFE }, tt('Risksiz faizde')) : null, data.paid ? key({ c: 'var(--ink3)' }, tt('Yatırılan')) : null),
    box, data.note ? h('p', { class: 'bn' }, data.note) : '');
  ro.observe(box);
  return { destroy: () => { ro.disconnect(); tip.hide(); } };
}
