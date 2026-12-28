// SVG grafikler. Kurallar: tek eksen, 2px çizgi, en çok 24px çubuk, 2px boşluk, silik ızgara, tek ipucu bütün serileri gösterir.
import { h, s, clear, css, rove } from '../core/dom.js';
import * as F from '../core/fmt.js';
import * as tip from './tip.js';
import { tt } from '../core/dil.js';
import * as O from './olcer.js';
import * as E from './olay.js';

const DAY = 864e5, { t2n, n2t, lower } = O;
export const color = (c, i = 0) => typeof c === 'number' ? `var(--s${Math.min(8, c)})` : c === 'up' || c === 'down' ? `var(--${c})` : c === 'mute' ? 'var(--ink3)' : c === 'hot' ? 'var(--accent)' : c === 'ink' ? 'var(--ink)' : `var(--s${Math.min(8, i + 1)})`;
const fin = v => typeof v === 'number' && isFinite(v);

// Bir eksenin bütün etiketleri aynı birimle yazılır. Logaritmik eksende adım yoktur, her etiket kendi birimindedir.
export const labels = (tk, f) => { const top = tk.step ? Math.max(...tk.ticks.map(Math.abs)) : 0; return tk.ticks.map(v => F.axis(v, f, tk.step || Math.abs(v) / 10 || 1, top)); };
export function nice(lo, hi, n = 5) {
  if (!(hi > lo)) { const p = Math.abs(lo) * 0.05 || 1; lo -= p; hi += p; }
  const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), q = raw / p;
  const st = (q >= 7.5 ? 10 : q >= 3.5 ? 5 : q >= 2.2 ? 2.5 : q >= 1.5 ? 2 : 1) * p, out = [];
  for (let v = Math.ceil(lo / st - 1e-9) * st; v <= hi + st * 1e-9; v += st) out.push(Math.abs(v) < st * 1e-9 ? 0 : +v.toPrecision(12));
  return { ticks: out, step: st };
}
function logTicks(lo, hi) {
  const out = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) for (const m of [1, 2, 5]) { const v = m * 10 ** e; if (v >= lo && v <= hi) out.push(v); }
  return out.length >= 3 ? out : nice(lo, hi).ticks;
}
// Genişliği izler, değişince yeniden çizer; ekrandan kalkınca izlemeyi bırakır.
function host(draw, height) {
  const el = h('div', { class: 'ch', style: { height: height + 'px' } });
  let w = 0;
  const ro = new ResizeObserver(() => { const n = Math.round(el.clientWidth); if (!el.isConnected) return; if (n && n !== w) { w = n; el.paint(); } });
  ro.observe(el);
  el.paint = () => { if (w) { tip.hide(); clear(el).append(draw(w, height, el)); } };
  return el;
}
const txt = (x, y, t, a = {}) => { const e = s('text', { x, y, ...a }); e.textContent = t; return e; };
const CH = 6.6, width = t => t.length * 6.65;          // 11 px Plex Mono'da bir harfin eni

function dateTicks(a, b, w) {
  const span = b - a, max = Math.max(2, Math.floor(w / 74)), mm = Math.max(3, Math.floor(w / 58)) + .5, out = [];      // ay ve yıl kısa yazılır, daha sık sığar
  const A = new Date(a * DAY), y0 = A.getUTCFullYear();
  if (span > 1500) { const ys = Math.ceil(span / 365 / mm) || 1; for (let y = Math.ceil(y0 / ys) * ys; ; y += ys) { const n = Date.UTC(y, 0, 1) / DAY; if (n > b) break; if (n >= a) out.push([n, String(y)]); } }
  else if (span > 75) { const ms = [1, 2, 3, 6, 12].find(k => span / 30.4 / k <= mm) || 12; for (let y = y0, m = 0; ; m += ms) { const n = Date.UTC(y, m, 1) / DAY; if (n > b) break; if (n >= a) { const d = new Date(n * DAY); out.push([n, d.getUTCMonth() === 0 ? String(d.getUTCFullYear()) : F.month3(d.getUTCMonth() + 1)]); } } }
  else { const ds = [1, 2, 5, 7, 14].find(k => span / k <= max) || 14; for (let n = Math.ceil(a); n <= b; n += ds) out.push([n, F.short(n2t(n))]); }
  return out;
}
const RANGES = [[tt('1A'), 31], [tt('3A'), 92], [tt('6A'), 183], [tt('1Y'), 366], [tt('3Y'), 1096], [tt('5Y'), 1827], [tt('Tümü'), 0]];
const DONEM = new Map([[31, tt('1 ay')], [92, tt('3 ay')], [183, tt('6 ay')], [365, tt('1 yıl')], [366, tt('1 yıl')], [1096, tt('3 yıl')], [1827, tt('5 yıl')]]);

export function line(b, bk) {
  const ss = b.series.map((q, i) => ({ ...q, x: q.d.map(t2n), col: color(q.color, i), on: q.on !== false, i }));
  if (!ss.length) return h('div', { class: 'er' }, b.empty || tt('Bu aralıkta veri yok'));
  const all = ss.flatMap(q => q.x.length ? [q.x[0], q.x[q.x.length - 1]] : []), X0 = Math.min(...all), X1 = Math.max(...all);
  const st = bk.state, H = b.h || 240;
  st.range ??= b.range ?? 0; st.base ??= !!b.base; st.log ??= !!b.logon; st.off ??= {};
  const isEst = (q, i) => !!q.fc && q.x[i] > t2n(q.fc);
  const val = (q, i, k) => { const v = q.v[i]; return !fin(v) ? null : st.base && b.base && k ? v / k * 100 : v; };
  const vis = () => ss.filter(q => !st.off[q.name]);
  // Aralık, başladığı gün ya da öncesindeki kapanıştan başlar: dönem yüzdesi getiri tablosundakiyle aynı çıkar
  const asof = (x, n) => { const i = lower(x, n + .5) - 1; return i >= 0 && n - x[i] < 15 ? i : -1; };
  const view = () => {
    if (!st.range) return [X0, X1];
    const a = O.geri(X1, st.range), q = vis()[0], i = q ? asof(q.x, a) : -1;
    return [Math.max(X0, i < 0 ? a : q.x[i]), X1];
  };
  const K = b.kiyas?.d?.length ? { ...b.kiyas, x: b.kiyas.d.map(t2n) } : null;          // başlıkta ve ölçüde yazan kıyas endeksi, çizilmez
  const kiyas = (a, z) => { const i = K ? asof(K.x, a) : -1, j = K ? asof(K.x, z) : -1; return i >= 0 && j > i ? (K.v[j] / K.v[i] - 1) * 100 : null; };
  // =100 açıkken görünen aralığın ilk değeri
  const base = (q, a, z) => { if (st.base && b.base) for (let i = lower(q.x, a), e = lower(q.x, z + .5); i < e; i++) if (fin(q.v[i]) && q.v[i] > 0) return q.v[i]; return null; };

  const draw = (w, H, el) => {
    const [a, z] = view(), OL = E.acik(b.olay), ML = 6, MT = 8, MB = OL ? 42 : 20, fm = b.f || 'n2', on = vis();
    let lo = Infinity, hi = -Infinity;
    for (const q of on) {
      q.a = lower(q.x, a); q.z = lower(q.x, z + .5);
      q.k = base(q, a, z);
      for (let i = q.a; i < q.z; i++) { const v = val(q, i, q.k); if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; } }
      if (q.kind === 'hist' || b.zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    }
    for (const r of b.refs || []) if (r[0] != null && !(st.base && b.base) && r[2] !== 'soft') { lo = Math.min(lo, r[0]); hi = Math.max(hi, r[0]); }
    const g = s('svg', { width: w, height: H, role: 'img', 'aria-label': b.title || '', tabindex: 0 });
    if (lo === Infinity) { g.append(txt(w / 2, H / 2, tt('Bu aralıkta veri yok'), { 'text-anchor': 'middle' })); return g; }
    const lg = st.log && lo > 0;
    if (lg) { const p = (hi / lo) ** .04; lo /= p; hi *= p; } else { const p = (hi - lo) * .06 || Math.abs(hi) * .05 || 1; if (!(lo === 0)) lo -= p; if (!(hi === 0)) hi += p; }
    const tk = lg ? { ticks: logTicks(lo, hi), step: 0 } : nice(lo, hi, Math.max(2, Math.floor((H - MT - MB) / 42)));
    const fa = st.base && b.base ? 'n1' : fm, lab = labels(tk, fa);
    const MR = Math.max(...lab.map(width), 30) + 10, W = w - ML - MR, HH = H - MT - MB;
    // Seyrek çubukta iki uçta yarım çubuk pay: ilk ve son çubuk komşusunun üstüne itilmez
    const hs = on.filter(q => q.kind === 'hist'), sq = W / Math.max(1, ...hs.map(q => q.z - q.a)), pad = hs.length && sq > 5 ? Math.min(13, sq / 2) : 0;
    const sx = n => ML + (z === a ? W / 2 : pad + (n - a) / (z - a) * (W - 2 * pad)), sy = v => MT + (lg ? 1 - Math.log(v / lo) / Math.log(hi / lo) : 1 - (v - lo) / (hi - lo)) * HH;
    tk.ticks.forEach((v, i) => { const y = Math.round(sy(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: v === 0 ? 'var(--line2)' : 'var(--grid)' }), txt(ML + W + 6, y + 3.5, lab[i])); });
    for (const [n, l] of dateTicks(a, z, W)) { const x = sx(n); if (x > ML + 12 && x < ML + W - 8) g.append(txt(x, H - 5, l, { 'text-anchor': 'middle' })); }
    for (const m of b.marks || []) { const x = sx(t2n(m[0])); if (x >= ML && x <= ML + W) g.append(s('line', { x1: x, x2: x, y1: MT, y2: MT + HH, stroke: m[2] ? color(m[2]) : 'var(--line2)', 'stroke-dasharray': '2 3' })); }
    const rs = (b.refs || []).filter(r => r[0] != null && !(st.base && b.base) && r[0] >= lo && r[0] <= hi), put = [], tags = [];
    for (const r of rs) {
      const y = sy(r[0]);
      g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }));
      if (!r[1]) continue;
      // etiket, serilerin, öteki kesik çizgilerin ve etiketlerin geçmediği yere konur: sol üst, sol alt, sağ üst, sağ alt; serilerin üstüne yazılır
      const t = `${r[1]} ${F.f(r[0], fm, b.dec)}`, tw = width(t);
      const hits = (x0, y0) => {
        let n = 0;
        for (const q of on) if (q.kind !== 'hist') for (let i = q.a; i < q.z; i++) { const v = val(q, i, q.k); if (v == null) continue; const x = sx(q.x[i]), yy = sy(v); if (x >= x0 - 4 && x <= x0 + tw + 4 && yy >= y0 - 12 && yy <= y0 + 4) n++; }
        for (const o of rs) if (o !== r && sy(o[0]) > y0 - 12 && sy(o[0]) < y0 + 4) n += 60;
        for (const p of put) if (x0 < p[2] && x0 + tw > p[0] && y0 - 12 < p[1] && y0 > p[1] - 12) n += 1e4;
        return n;
      };
      const at = [[ML + 4, y - 4], [ML + 4, y + 13], [ML + W - tw - 8, y - 4], [ML + W - tw - 8, y + 13]].filter(p => p[1] > MT + 8 && p[1] < MT + HH - 2);
      const [px, py] = at.map(p => [p, hits(...p)]).sort((p, q) => p[1] - q[1])[0]?.[0] || [ML + 4, y - 4];
      put.push([px, py, px + tw]); tags.push(txt(px, py, t, { style: 'paint-order:stroke;stroke:var(--panel);stroke-width:4px' }));
    }
    if (st.base && b.base && lo < 100 && hi > 100) g.append(s('line', { x1: ML, x2: ML + W, y1: sy(100), y2: sy(100), stroke: 'var(--ink3)', 'stroke-dasharray': '6 4' }));
    for (const q of on) {
      if (q.kind === 'hist') {
        const n = q.z - q.a, bw = Math.max(1, Math.min(24, W / Math.max(1, n) / hs.length - (W / n > 5 ? 2 : .4))), y0 = sy(Math.max(lo, Math.min(hi, 0))), off = (hs.indexOf(q) - (hs.length - 1) / 2) * (bw + 1);
        const P = { up: '', down: '', x: '' };
        // Sık sütunda her gün komşusuna kadar uzanır: hafta sonları kara çizgi gibi görünmesin. Uzun boşluk (beş aralıktan büyük) yine boş kalır.
        const med = W / Math.max(1, n), half = (i, j) => { const g = j < q.a || j >= q.z ? med : Math.abs(sx(q.x[i]) - sx(q.x[j])); return (g > 5 * med ? med : g) / 2; };
        if (hs.length === 1 && med <= 5) for (let i = q.a; i < q.z; i++) {
          const v = val(q, i, q.k); if (v == null || v === 0) continue;
          const x = sx(q.x[i]), l = Math.max(ML, x - half(i, i - 1)), r = Math.min(ML + W, x + half(i, i + 1) + .2);
          P[q.color === 'sign' ? (v > 0 ? 'up' : 'down') : 'x'] += `M${l.toFixed(1)} ${y0.toFixed(1)}H${r.toFixed(1)}V${sy(v).toFixed(1)}H${l.toFixed(1)}Z`;
        } else for (let i = q.a; i < q.z; i++) { const v = val(q, i, q.k); if (v == null || v === 0) continue; const x = Math.max(ML, Math.min(ML + W - bw, sx(q.x[i]) - bw / 2 + off)); P[q.color === 'sign' ? (v > 0 ? 'up' : 'down') : 'x'] += bar(x, y0, bw, sy(v) - y0); }
        for (const k in P) if (P[k]) g.append(s('path', { d: P[k], fill: k === 'x' ? q.col : `var(--${k})` }));
        continue;
      }
      let d = '', d2 = '', pen = false, last = null, first = null, end = null, ar = '';          // d2: fc gününden sonrası (tahmin), kesik çizgi
      for (let i = q.a; i < q.z; i++) {
        const v = val(q, i, q.k);
        if (v == null || lg && v <= 0) { pen = false; continue; }
        const x = sx(q.x[i]).toFixed(1), y = sy(v).toFixed(1);
        const p = pen ? (q.kind === 'step' ? `H${x}V${y}` : `L${x} ${y}`) : `M${x} ${y}`, est = isEst(q, i);
        if (est) d2 += (d2 || !pen ? '' : `M${last[0]} ${last[1]}`) + p; else { d += p; end = [x, y]; }
        pen = true; last = [x, y]; first ??= x;
      }
      if (d2) g.append(s('path', { d: d2, fill: 'none', stroke: q.col, 'stroke-width': q.w || 2, 'stroke-linejoin': 'round', 'stroke-dasharray': '5 4' }));
      if (!d) continue;
      if (q.kind === 'area') { const y0 = sy(lg ? lo : Math.max(lo, Math.min(hi, 0))); ar = d + `L${last[0]} ${y0}L${first} ${y0}Z`; if (!/M.*M/.test(d)) g.append(s('path', { d: ar, fill: q.col, opacity: .1 })); }
      g.append(s('path', { d, fill: 'none', stroke: q.col, 'stroke-width': q.w || 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'stroke-dasharray': q.dash ? '5 4' : null }));
      if (last && q.z === q.x.length && !q.dash) g.append(s('circle', { cx: end[0], cy: end[1], r: 4, fill: q.col, stroke: 'var(--panel)', 'stroke-width': 2 }));
    }
    // imler: [gün, değer, 'up'|'down', ad, büyüklük 0-1]. Alış çizginin altında yukarı, satış üstünde aşağı bakan ok
    if (!(st.base && b.base)) for (const m of b.imler || []) { const x = sx(t2n(m[0])), u = m[2] === 'up', r = 4 + 5 * (m[4] ?? .3), y = sy(m[1]) + (u ? 6 : -6), k = u ? 1 : -1; if (fin(m[1]) && x >= ML && x <= ML + W) g.append(s('path', { d: `M${x} ${y}l${r} ${k * r * 1.5}h${-2 * r}Z`, fill: color(m[2]), stroke: 'var(--panel)', 'stroke-width': 1 })); }
    g.append(...tags);
    // artı imleci
    const mz = s('g', { class: 'olc', 'pointer-events': 'none' }), cur = s('g', { visibility: 'hidden', 'pointer-events': 'none' }), vl = s('line', { y1: MT, y2: MT + HH, stroke: 'var(--ink3)' }), dots = on.map(q => s('circle', { r: 4, fill: q.col, stroke: 'var(--panel)', 'stroke-width': 2 })), says = s('g');
    cur.append(vl, ...dots.filter((_, i) => on[i].kind !== 'hist'), says);
    g.append(mz, cur);
    const xs = [...new Set(on.flatMap(q => q.x.slice(q.a, q.z)))].sort((p, q) => p - q);
    let at = -1;
    // Serinin o gündeki sırası; başka takvimde işleyen seride birkaç gün öncesine bakılır, daha eskisi boş sayılır
    const nth = (q, n) => {
      let k = lower(q.x, n + .5) - 1; if (k >= q.a && !fin(q.v[k])) k = -1;
      const slack = Math.max(4, (z - a) / 60, q.f === 'm' ? 40 : 0);
      return k >= q.a && n - q.x[k] <= (q.slack || (q.x.length > 1 ? Math.max(slack, (q.x[q.x.length - 1] - q.x[0]) / q.x.length * 1.6) : slack)) ? k : -1;
    };
    const say = (q, k, v) => st.base && b.base ? F.num(v, 1) + (v == null ? '' : `  (${F.pct(v - 100, 1, true)})`) : F.f(v, O.bicim(b, q), b.dec) + (k >= 0 && isEst(q, k) ? ' ' + tt('tahmin') : '');
    // İmleci n gününe koyar; dönen: her serinin o gündeki değeri
    const point = n => {
      const x = sx(n); cur.setAttribute('visibility', 'visible'); vl.setAttribute('x1', x); vl.setAttribute('x2', x);
      return on.map((q, j) => {
        const k = nth(q, n), v = k >= 0 ? val(q, k, q.k) : null;
        dots[j].setAttribute('visibility', k >= 0 ? 'inherit' : 'hidden');          // 'visible' olsaydı imleç gizlenince noktalar kalırdı
        if (k >= 0 && q.kind !== 'hist') { dots[j].setAttribute('cx', x); dots[j].setAttribute('cy', sy(v)); }
        return { name: q.name, value: say(q, k, v), color: q.col, y: v == null ? null : sy(v) };
      });
    };
    const day = n => b.xf === 'y' ? F.f(n2t(n), 'y') : b.xf === 'ym' ? F.ym(n2t(n)) : F.dayLong(n2t(n));
    const near = n => { let i = lower(xs, n); if (i > 0 && (i >= xs.length || n - xs[i - 1] < xs[i] - n)) i--; return i; };
    const bul = cx => { const bx = g.getBoundingClientRect(); return Math.max(0, near(a + (cx - bx.left - ML - pad) / (W - 2 * pad) * (z - a))); };
    const go = (i, cx, cy) => {
      if (!xs.length) return;
      at = Math.max(0, Math.min(xs.length - 1, i));
      const n = xs[at], x = sx(n), r = point(n); clear(says);
      for (const m of b.marks || []) if (Math.abs(t2n(m[0]) - n) <= Math.max(1, (z - a) / W * 4)) r.push({ name: m[1], value: F.date(m[0]) });
      if (OL) for (const m of OL) if (Math.abs(m.n - n) <= Math.max(.5, (z - a) / W * 2)) r.push({ name: m.t, value: F.short(m.d) });
      for (const m of (b.imler || []).filter(m => Math.abs(t2n(m[0]) - n) <= Math.max(1, (z - a) / W * 4)).slice(0, 6)) r.push({ name: m[3], value: F.date(m[0]), color: color(m[2]) });
      for (const q of b.refs || []) if (q[1] && !(st.base && b.base)) r.push({ name: q[1], value: F.f(q[0], fm, b.dec) });
      const bx = g.getBoundingClientRect();
      const ku = tip.rows(day(n), r); if (O.acemi()) ku.append(h('div', { class: 'ip' }, tt('Sürükle: iki gün arasını ölçer')));
      tip.show(cx ?? bx.left + x, cy ?? bx.top + MT + 20, ku); es(el, n);
    };
    const off = () => { cur.setAttribute('visibility', 'hidden'); tip.hide(); es(el, null); };
    // Aynı satırdaki öteki zaman grafiğinin imleci: çizgi, noktalar ve en çok üç serinin değeri
    el.imlec = n => {
      clear(says); if (n == null || !xs.length || n < a - 1 || n > z + 1) { cur.setAttribute('visibility', 'hidden'); return; }
      const r = point(xs[near(n)]).filter(q => q.y != null), x = sx(xs[near(n)]), son = []; if (r.length > 3) return;
      for (const q of r.sort((p, o) => p.y - o.y)) { const tw = width(q.value), l = x + tw + 12 > ML + W, y = Math.max(q.y + 4, (son[son.length - 1] ?? -99) + 13); son.push(y); says.append(txt(l ? x - 9 : x + 9, y, q.value, { 'text-anchor': l ? 'end' : 'start', class: 'ha', style: 'fill:var(--ink)' })); }
    };

    // -- ölçme --
    // Etiket tek satırdır; seri birden çoksa ya da yer darsa altındaki satırlara iner. Çizginin geçmediği yere, önce üste konur.
    const olc = () => {
      clear(mz); const m = st.olc && st.olc.slice().sort((p, q) => p - q); g.setAttribute('aria-label', b.title || '');
      if (!m || m[0] === m[1] || m[1] < a - 1 || m[0] > z + 1) return;
      const qs = on.map(q => ({ q, i: nth(q, m[0]), j: nth(q, m[1]) })).filter(r => r.i >= 0 && r.j > r.i), x0 = Math.max(ML, sx(m[0])), x1 = Math.min(ML + W, sx(m[1])); if (!qs.length) return;
      const eq = st.base && b.base, rs = qs.map(r => ({ ...r, k: O.tur(b, r.q, eq) })).map(r => ({ ...r, s: O.degisim(b, r.q, r.i, r.j, r.k) })).filter(r => r.s), f = rs[0] || qs[0], gun = f.q.x[f.j] - f.q.x[f.i];
      // Tek serinin ölçüldüğü yerde o serinin iki günü yazar: seyrek tahminde imlecin durduğu gün serinin noktası olmayabilir
      const [d0, d1] = rs.length === 1 ? [f.q.x[f.i], f.q.x[f.j]] : m, ar = O.aralik(n2t(d0), n2t(d1), b.xf, n2t(X1)), sr = O.sure(f.q, f.i, f.j, b.tam, d0, d1), tek = rs.length === 1 && on.length === 1, ky = rs.some(r => r.k === 'yuzde') ? kiyas(m[0], m[1]) : null, yl = tek && rs[0].k === 'yuzde' ? O.yillik(rs[0].s.v, gun) : null;
      const M = ' · ', ink = 'var(--ink)', ink2 = 'var(--ink2)', ton = c => c ? `var(--${c})` : ink, yaz = yl != null ? [[M, ink2], [tt`yılda ${O.yuzde(yl)}`, ink2]] : [];
      let sat = tek ? [[[ar + M, ink2], [rs[0].s.t, ton(rs[0].s.c)], [M + sr, ink2], ...yaz]] : [[[ar + M + sr, ink2]], ...rs.map(r => [[r.s.t, ton(r.s.c), r.q.col, r.q.name]])];
      const en = q => q.reduce((p, [t, , c, ad]) => p + width(t) + (c ? width(ad) + 34 : 0), 0);
      if (tek && en(sat[0]) + 14 > W) sat = [[[ar + M + sr, ink2]], [[rs[0].s.t, ton(rs[0].s.c)], ...yaz]];
      if (ky != null) sat.push(tek ? [[K.n + ' ', ink2], [O.yuzde(ky), ton(F.tone(ky, 'pct'))]] : [[O.yuzde(ky), ton(F.tone(ky, 'pct')), 'none', K.n]]);
      const bw = Math.min(W, Math.max(...sat.map(en)) + 14), bh = sat.length * 15 + 5, bx = Math.max(ML, Math.min(ML + W - bw, (x0 + x1 - bw) / 2));
      let up = Infinity, dn = -Infinity;
      for (const q of on) for (let i = q.a; i < q.z; i++) { const x = sx(q.x[i]), v = val(q, i, q.k); if (v == null || x < bx - 4 || x > bx + bw + 4) continue; const y = sy(v); up = Math.min(up, y); dn = Math.max(dn, q.kind === 'hist' ? MT + HH : y); }
      const by = up > MT + bh + 5 || up - MT >= MT + HH - dn ? MT : MT + HH - bh - 1;
      mz.append(s('rect', { x: x0, y: MT, width: Math.max(1, x1 - x0), height: HH, fill: ink, opacity: .09 }), ...[x0, x1].map(x => s('line', { x1: x, x2: x, y1: MT, y2: MT + HH, stroke: 'var(--ink3)' })));
      for (const r of rs) if (r.q.kind !== 'hist') for (const i of [r.i, r.j]) { const v = val(r.q, i, r.q.k); if (v != null) mz.append(s('circle', { cx: sx(r.q.x[i]), cy: sy(v), r: 4, fill: r.q.col, stroke: 'var(--panel)', 'stroke-width': 2 })); }
      mz.append(s('rect', { x: bx + .5, y: by + .5, width: bw - 1, height: bh, fill: 'var(--raise2)', stroke: 'var(--line2)' }));
      sat.forEach((q, n) => {
        const y = by + 14 + n * 15; let x = bx + 7;
        for (const [t, c, col, ad] of q) {
          if (col) { if (col !== 'none') mz.append(s('rect', { x, y: y - 5, width: 11, height: 3, fill: col })); mz.append(txt(x + 17, y, ad, { style: `fill:${ink2}` }), txt(bx + bw - 7, y, t, { 'text-anchor': 'end', style: `fill:${c};font-weight:600` })); }
          else { mz.append(txt(x + (t.length - t.trimStart().length) * CH, y, t.trim(), { style: `fill:${c}${c === ink2 ? '' : ';font-weight:600'}` })); x += t.length * CH; }
        }
      });
      g.setAttribute('aria-label', [b.title, sat.map(q => q.map(([t, , c, ad]) => c ? `${ad} ${t}` : t).join('')).join(', ')].filter(Boolean).join(': '));
    };
    // Sürükleme pencereden izlenir: fare grafiğin dışına çıksa da, arada ekran yenilenip çizim değişse de ölçü sürer. Dikey parmak hareketi sayfanındır (touch-action).
    st.yer = { bul: cx => xs[bul(cx)], olc, off };
    g.addEventListener('pointerdown', e => {
      if (e.button || !xs.length || e.target.closest?.('.oi')) return;
      const id = e.pointerId, p0 = e.clientX, n0 = xs[bul(p0)], old = st.olc; st.sur = 1;
      if (e.pointerType === 'touch') go(bul(p0), p0, e.clientY);
      const git = m => { if (m.pointerId !== id || st.sur === 1 && Math.abs(m.clientX - p0) < 5) return; st.sur = 2; st.yer.off(); st.olc = [n0, st.yer.bul(m.clientX)]; st.yer.olc(); };
      const bit = m => {
        if (m.pointerId !== id) return; for (const [n, f] of [['pointermove', git], ['pointerup', bit], ['pointercancel', bit]]) removeEventListener(n, f, true);
        const cek = st.sur === 2; st.sur = 0; if (m.type === 'pointercancel') st.olc = old; else if (!cek || st.olc[0] === st.olc[1]) st.olc = null; else O.ogrendi();
        st.yer.olc();
      };
      for (const [n, f] of [['pointermove', git], ['pointerup', bit], ['pointercancel', bit]]) addEventListener(n, f, true);
    });
    g.addEventListener('pointermove', e => { if (!st.sur && !e.target.closest?.('.oi')) go(bul(e.clientX), e.clientX, e.clientY); });
    g.addEventListener('pointerleave', e => { if (!st.sur && e.pointerType !== 'touch') off(); }); g.addEventListener('blur', off);
    // Klavye: oklar imleci gezdirir, Shift ile basılınca imlecin durduğu günden ölçer; Esc ölçüyü siler
    g.addEventListener('keydown', e => {
      const k = { ArrowLeft: -1, ArrowRight: 1, PageUp: -20, PageDown: 20 }[e.key]; if (e.target !== g) return;
      if (e.key === 'Escape' && st.olc) { e.preventDefault(); e.stopPropagation(); st.olc = null; olc(); return; }
      if (!k || !xs.length) return;
      e.preventDefault(); e.stopPropagation(); const n0 = st.olc?.[0] ?? xs[at < 0 ? xs.length - 1 : at]; go((at < 0 ? xs.length - 1 : at) + k);
      if (e.shiftKey) { st.olc = [n0, xs[at]]; olc(); tip.hide(); }
    });
    if (OL) E.ciz(g, OL.filter(m => m.n >= a - 1 && m.n <= z + 1), { sx: n => Math.max(ML + 8, Math.min(ML + W - 8, sx(n))), y: MT + HH + 13, bk, gun: n => { point(xs[near(n)]); clear(says); }, off });
    olc();
    return g;
  };
  const el = host(draw, H), root = h('div'), bar0 = h('div', { class: 'cl' }); el.classList.add('zs');
  // Görünen aralığın değişimi; aralık düğmesiyle birlikte değişir
  const donem = () => {
    const q = ss[0], k = O.tur(b, q); if (ss.length > 1 || !(b.donem ?? (b.f === 'px' && b.ranges !== false && X1 - X0 > 120)) || k !== 'yuzde' && k !== 'puan') return null;
    const [a, z] = view(); let i = lower(q.x, a), j = lower(q.x, z + .5) - 1; while (i < j && !fin(q.v[i])) i++; while (j > i && (!fin(q.v[j]) || isEst(q, j))) j--;
    const r = j > i && O.degisim(b, q, i, j, k); if (!r) return null;
    const t0 = st.range && O.geri(X1, st.range), ad = t0 && t0 >= X0 && DONEM.get(st.range), ky = k === 'yuzde' ? kiyas(t0 && ad ? t0 : q.x[i], q.x[j]) : null, uc = n => `${F.date(q.d[n])} ${F.f(q.v[n], b.f || 'n2', b.dec)}`;
    return O.yazdonem({ ad: ad || `${F.ym(q.d[i])} → ${F.ym(q.d[j])}`, t: r.t, c: r.c, n: ky == null ? '' : K.n, k: O.yuzde(ky), kc: F.tone(ky, 'pct') }, `${uc(i)} → ${uc(j)}`);
  };
  const legend = () => {
    clear(bar0); const dn = donem(); if (dn) bar0.append(dn);
    if (ss.length > 1) for (const q of ss) {
      let i = q.v.length - 1; while (i >= 0 && (!fin(q.v[i]) || isEst(q, i))) i--;          // açıklamada son gerçekleşen değer yazar
      const k = base(q, ...view());
      bar0.append(h('button', { 'aria-pressed': String(!st.off[q.name]), onclick: () => { st.off[q.name] = !st.off[q.name]; if (!vis().length) st.off = {}; legend(); el.paint(); } }, h('i', { class: q.kind === 'hist' ? 'bx' : '', style: { background: q.col } }), q.name, i >= 0 && ss.length <= 8 ? h('b', { style: { 'font-weight': 500, color: 'var(--ink)' } }, k ? F.num(q.v[i] / k * 100, 1) : F.f(q.v[i], q.f && q.f !== 'm' ? q.f : b.f || 'n2', b.dec)) : null,
        i >= 0 && ss.length <= 8 && Math.floor(q.d[i] / 100) > Math.floor(F.today() / 100) ? h('small', { class: 'mute' }, F.ym(q.d[i])) : null));          // ileri tarihli değer bugünkü sanılmasın
    }
    const tools = h('span', { class: 'rg' });
    const tg = (l, k, t) => tools.append(h('button', { 'aria-pressed': String(st[k]), 'data-tip': t, onclick: () => { st[k] = !st[k]; legend(); el.paint(); } }, l));
    if (b.olay?.v?.length) tools.append(E.dugme(b.olay, () => { legend(); el.paint(); }));
    if (b.base) tg('=100', 'base', tt('Serileri görünen aralığın başında 100’e eşitler'));
    if (b.log) tg(tt('Log'), 'log', tt('Logaritmik eksen: eşit yükseklik eşit yüzde değişimi gösterir'));
    if (b.ranges !== false && X1 - X0 > 120) for (const [l, n] of RANGES) if (!n || n < (X1 - X0) * .98) tools.append(h('button', { 'aria-pressed': String((st.range || 0) === n), onclick: () => { st.range = n; const [a, z] = view(); if (st.olc && (Math.min(...st.olc) < a - 1 || Math.max(...st.olc) > z + 1)) st.olc = null; legend(); el.paint(); } }, l));
    if (tools.childNodes.length) bar0.append(tools);
    bar0.hidden = !bar0.childNodes.length;
  };
  legend();
  root.append(bar0, el);
  return root;
}
// Aynı satırdaki (R.row) zaman grafiklerinde imleç birlikte gezer
function es(el, n) { for (const x of el.closest('.rw')?.querySelectorAll('.ch.zs') || []) if (x !== el) x.imlec?.(n); }
// Taban çizgisinden başlayan, yalnız veri ucu yuvarlak çubuk
function bar(x, y0, w, dy, r = 4) {
  const q = Math.min(r, w / 2, Math.abs(dy)), k = dy < 0 ? -1 : 1, y = y0 + dy;
  if (w < 4) return `M${x.toFixed(1)} ${y0.toFixed(1)}V${y.toFixed(1)}h${w.toFixed(1)}V${y0.toFixed(1)}Z`;
  return `M${x.toFixed(1)} ${y0.toFixed(1)}V${(y - k * q).toFixed(1)}q0 ${(k * q).toFixed(1)} ${q} ${(k * q).toFixed(1)}h${(w - 2 * q).toFixed(1)}q${q} 0 ${q} ${(-k * q).toFixed(1)}V${y0.toFixed(1)}Z`;
}
function barh(x0, y, dx, hh, r = 4) {
  const q = Math.min(r, hh / 2, Math.abs(dx)), k = dx < 0 ? -1 : 1, x = x0 + dx;
  return `M${x0.toFixed(1)} ${y.toFixed(1)}H${(x - k * q).toFixed(1)}q${(k * q).toFixed(1)} 0 ${(k * q).toFixed(1)} ${q}v${(hh - 2 * q).toFixed(1)}q0 ${q} ${(-k * q).toFixed(1)} ${q}H${x0.toFixed(1)}Z`;
}

export function bars(b, bk) {
  const ss = b.series.map((q, i) => ({ ...q, col: color(q.color, i) })), n = b.cats.length, fm = b.f || 'n2';
  if (!n) return h('div', { class: 'er' }, tt('Veri yok'));
  const paint = (q, v, i) => i === b.hot ? 'var(--accent)' : b.sign || q.color === 'sign' ? (v >= 0 ? 'var(--up)' : 'var(--down)') : q.col;          // hot: ekrandaki şirketin çubuğu
  const root = h('div');
  if (ss.length > 1) root.append(h('div', { class: 'cl' }, ss.map(q => h('span', { style: { display: 'inline-flex', 'align-items': 'center', gap: '6px' } }, h('i', { class: 'bx', style: { background: q.col } }), q.name))));
  const ext = () => {
    let lo = Math.min(0, b.lo ?? 0), hi = Math.max(0, b.hi ?? 0);          // lo, hi: ölçeğin en az kapsayacağı aralık (0–100 puan gibi)
    for (let i = 0; i < n; i++) {
      if (b.stack) { let p = 0, m = 0; for (const q of ss) { const v = q.v[i]; if (fin(v)) v > 0 ? p += v : m += v; } hi = Math.max(hi, p); lo = Math.min(lo, m); }
      else for (const q of ss) if (fin(q.v[i])) { hi = Math.max(hi, q.v[i]); lo = Math.min(lo, q.v[i]); }
    }
    for (const r of b.refs || []) if (fin(r[0])) { hi = Math.max(hi, r[0]); lo = Math.min(lo, r[0]); }
    return [lo, hi];
  };
  const hover = (e, i) => tip.show(e.clientX, e.clientY, tip.rows(String(b.cats[i]), [...ss.map(q => ({ name: q.name, value: F.f(q.v[i], q.f || fm), color: paint(q, q.v[i], i) })), ...(b.refs || []).map(r => ({ name: r[1], value: F.f(r[0], fm) })), ...(b.tips?.[i] || []).map(t => ({ name: t[0], value: t[1] }))]));
  const hit = (i, a) => { const e = s('rect', { ...a, fill: 'transparent', tabindex: 0, role: 'img', 'aria-label': `${b.cats[i]}: ${ss.map(q => q.name + ' ' + F.f(q.v[i], fm)).join(', ')}`, style: b.cmds ? 'cursor:pointer' : '' }); e.addEventListener('pointermove', x => { e.setAttribute('fill', 'rgba(128,128,128,.13)'); hover(x, i); }); e.addEventListener('pointerleave', () => { e.setAttribute('fill', 'transparent'); tip.hide(); }); e.addEventListener('focus', () => { const r = e.getBoundingClientRect(); hover({ clientX: r.left, clientY: r.bottom }, i); }); if (b.cmds?.[i]) e.addEventListener('click', () => bk.open(b.cmds[i])); return e; };

  if (b.horiz) {
    const k = b.stack ? 1 : ss.length, bh = k > 1 ? 9 : 14, rowh = Math.max(20, k * (bh + 2) + 6), H = n * rowh + (b.refs?.length ? 20 : 6);
    root.append(host(w => {
      const g = s('svg', { width: w, height: H }), [lo, hi] = ext(), LW = Math.min(w * (w < 420 ? .58 : .42), Math.max(...b.cats.map(c => width(String(c)))) + 12);
      const over = [], vw = Math.max(...ss.flatMap(q => q.v.map(v => width(F.f(v, fm))))) + 8, neg = lo < 0 ? vw : 0, W = w - LW - neg - vw, sx = v => LW + neg + (v - lo) / ((hi - lo) || 1) * W;
      for (let i = 0; i < n; i++) {
        const y = i * rowh + 3, c = String(b.cats[i]), m = Math.floor((LW - 10) / 6.65);
        g.append(txt(LW - 8, y + rowh / 2 + 1, c.length > m ? c.slice(0, m - 1) + '…' : c, { 'text-anchor': 'end' }));
        let p = 0, q0 = 0;
        ss.forEach((q, j) => {
          const v = q.v[i]; if (!fin(v)) return;
          const yy = y + (rowh - k * (bh + 2)) / 2 - 1 + (b.stack ? 0 : j * (bh + 2));
          if (b.stack) { const a = v > 0 ? p : q0; g.append(s('rect', { x: Math.min(sx(a), sx(a + v)) + 1, y: yy, width: Math.max(0, Math.abs(sx(a + v) - sx(a)) - 2), height: bh, fill: q.col })); v > 0 ? p += v : q0 += v; return; }
          g.append(s('path', { d: barh(sx(0), yy, sx(v) - sx(0), bh), fill: paint(q, v, i) }));
          over.push(txt(v < 0 ? sx(v) - 5 : sx(v) + 5, yy + bh / 2 + 4, F.f(v, fm), { 'text-anchor': v < 0 ? 'end' : 'start', class: 'ha', style: 'fill:var(--ink);stroke-width:6px' }));
        });
        if (b.stack) over.push(txt(sx(p) + 5, y + rowh / 2 + 1, F.f(p + q0, fm), { class: 'ha', style: 'fill:var(--ink);stroke-width:6px' }));
        over.push(hit(i, { x: 0, y: i * rowh, width: w, height: rowh }));
      }
      for (const r of b.refs || []) if (fin(r[0])) g.append(s('line', { x1: sx(r[0]), x2: sx(r[0]), y1: 0, y2: n * rowh, stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }), txt(sx(r[0]), H - 4, `${r[1]} ${F.f(r[0], fm)}`, { 'text-anchor': 'middle' }));
      g.append(...over); return g;          // değer yazısı kesik çizginin üstünde kalır
    }, H));
    return root;
  }
  root.append(host((w, H) => {
    const g = s('svg', { width: w, height: H, role: 'img', 'aria-label': b.title || '' }); let [lo, hi] = ext();
    const MT = 16, long = Math.max(...b.cats.map(c => width(String(c)))), HH0 = H - MT, tk = nice(lo, hi, Math.max(2, Math.floor(HH0 / 46)));
    if (hi > 0) hi = Math.max(hi, tk.ticks[tk.ticks.length - 1]); if (lo < 0) lo = Math.min(lo, tk.ticks[0]);
    if (lo < 0 && ss.length === 1 && b.labels !== false) lo -= (hi - lo) * .09;          // eksi değerin etiketi alttaki ada binmesin
    const lab = labels(tk, fm), MR = Math.max(...lab.map(width), 24) + 10, W = w - MR - 4, bw0 = W / n, rot = long > bw0 - 4 && n > 1, every = rot ? Math.max(1, Math.ceil((long + 10) / bw0), Math.ceil((long * 1.5 + 8) / bw0 - .5)) : 1, MB = 20, HH = H - MT - MB;
    const sy = v => MT + (1 - (v - lo) / ((hi - lo) || 1)) * HH, k = b.stack ? 1 : ss.length, bw = Math.max(1, Math.min(24, (bw0 * .8 - (k - 1) * 2) / k)), used = k * bw + (k - 1) * 2;
    tk.ticks.forEach((v, i) => { const y = Math.round(sy(v)) + .5; g.append(s('line', { x1: 4, x2: 4 + W, y1: y, y2: y, stroke: v === 0 ? 'var(--line2)' : 'var(--grid)' }), txt(4 + W + 6, y + 3.5, lab[i])); });
    const tags = ss.length === 1 && b.labels !== false ? ss[0].v.map(v => fin(v) ? F.f(v, fm) : '') : [], fits = tags.every(t => width(t) < bw0 - 2);      // değerler ya hepsinde ya hiçbirinde yazar
    const over = [];
    for (let i = 0; i < n; i++) {
      const x = 4 + bw0 * i + (bw0 - used) / 2;
      let p = 0, m = 0;
      ss.forEach((q, j) => {
        const v = q.v[i]; if (!fin(v) || !v) return;
        if (b.stack) { const a = v > 0 ? p : m, y1 = sy(a), y2 = sy(a + v); g.append(s('rect', { x, y: Math.min(y1, y2) + 1, width: bw, height: Math.max(0, Math.abs(y2 - y1) - 2), fill: q.col })); v > 0 ? p += v : m += v; }
        else g.append(s('path', { d: bar(x + j * (bw + 2), sy(0), bw, sy(v) - sy(0)), fill: paint(q, v, i) }));
      });
      if (fits && tags[i]) { const v = ss[0].v[i]; over.push(txt(x + bw / 2, v >= 0 ? sy(v) - 4 : sy(v) + 12, tags[i], { 'text-anchor': 'middle', class: 'ha', style: 'fill:var(--ink)' })); }
      if (i % every === 0) g.append(txt(4 + bw0 * (i + .5), H - 5, String(b.cats[i]), { 'text-anchor': every > 1 && i === 0 ? 'start' : 'middle', ...(every > 1 && i === 0 ? { x: 4 } : {}) }));
      over.push(hit(i, { x: 4 + bw0 * i, y: MT, width: bw0, height: HH }));
    }
    // kesik çizginin adı çubuğa ve değer yazısına binmeyen yere: çizginin üstü, altı; hiçbiri boş değilse tepeye, örnek çizgiyle
    const top = i => b.stack ? ss.reduce((a, q) => a + Math.max(0, q.v[i] || 0), 0) : Math.max(...ss.map(q => q.v[i] || 0)), put = [];
    for (const r of b.refs || []) if (fin(r[0])) {
      const t = `${r[1]} ${F.f(r[0], fm)}`, tw = width(t), y0 = sy(r[0]), cost = ([x0, y, e]) => {
        const a = e ? x0 - 22 : x0; let c = 0;
        for (let i = 0; i < n; i++) {
          const x = 4 + bw0 * i + (bw0 - used) / 2, m = x + used / 2, v = top(i), q = fits && tags[i] ? width(tags[i]) / 2 : 0, ty = v >= 0 ? sy(v) - 4 : sy(v) + 12;
          if (x < x0 + tw && x + used > a && sy(v) < y + 3) c += 2;
          if (q && m - q < x0 + tw + 3 && m + q > a - 3 && Math.abs(ty - y) < 11) c += 3;
        }
        for (const z of put) if (z[0] < x0 + tw && z[1] > a && Math.abs(z[2] - y) < 11) c += 3;
        return c;
      };
      const x1 = Math.max(8, W - tw), at = [[8, y0 - 4], [x1, y0 - 4], [8, y0 + 12], [x1, y0 + 12], [30, 9, 1], [x1, 9, 1]].map(q => [q, cost(q)]).reduce((a, q) => q[1] < a[1] ? q : a)[0];
      put.push([at[2] ? at[0] - 22 : at[0], at[0] + tw, at[1]]);
      g.append(s('line', { x1: 4, x2: 4 + W, y1: y0, y2: y0, stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }), txt(at[0], at[1], t, { style: 'paint-order:stroke;stroke:var(--panel);stroke-width:4px' }));
      if (at[2]) g.append(s('line', { x1: at[0] - 21, x2: at[0] - 5, y1: at[1] - 4, y2: at[1] - 4, stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }));
    }
    g.append(...over); return g;
  }, b.h || 220));
  return root;
}

// Ad noktanın hemen yanına yazılır; noktaya ya da başka ada binecekse az nokta varken ince bir çizgiyle uzağa, çok nokta varken hiç (ipucunda ve tabloda durur)
export function names(g, P, sx, sy, [x0, y0, x1, y1], busy = [], bag = true) {
  const taken = [...P.map(p => [sx(p.x) - 5, sy(p.y) - 5, sx(p.x) + 5, sy(p.y) + 5]), ...busy], few = bag && P.length <= 40, left = [];
  const put = (p, i, at, lead) => {
    const x = sx(p.x), y = sy(p.y), tw = width(p.l);
    for (const [dx, dy, an] of at) {
      const l = x + dx - (an === 'end' ? tw : an === 'middle' ? tw / 2 : 0), q = [l - 1, y + dy - 9, l + tw + 1, y + dy + 3];
      if (q[0] < x0 || q[2] > x1 || q[1] < y0 || q[3] > y1 || taken.some((t, j) => j !== i && q[0] < t[2] && q[2] > t[0] && q[1] < t[3] && q[3] > t[1])) continue;
      taken.push(q);
      if (lead) g.append(s('line', { x1: x, y1: y, x2: Math.max(q[0], Math.min(q[2], x)), y2: dy < 0 ? q[3] : q[1], stroke: 'var(--ink3)', 'stroke-width': 1 }));
      g.append(txt(x + dx, y + dy, p.l, { 'text-anchor': an, class: 'ha' })); return true;
    }
    return false;
  };
  P.forEach((p, i) => { if (p.l && !put(p, i, [[8, 4, 'start'], [-8, 4, 'end'], [0, -9, 'middle'], [0, 17, 'middle'], [7, -5, 'start'], [-7, -5, 'end'], [7, 14, 'start'], [-7, 14, 'end']])) left.push([p, i]); });
  if (few) for (const [p, i] of left) put(p, i, [18, 30, 44, 60].flatMap(r => [[r * .6, -r, 'start'], [-r * .6, -r, 'end'], [r * .6, r + 8, 'start'], [-r * .6, r + 8, 'end'], [0, -r, 'middle'], [0, r + 8, 'middle']]), true);
}
export function scatter(b, bk) {
  const P = b.pts.filter(p => fin(p.x) && fin(p.y)), root = h('div');
  // lx, ly: logaritmik eksen. Değerler kendi birimindedir; doğru (line) logaritması alınmış eksende verilir
  const LX = b.lx ? Math.log10 : v => v, LY = b.ly ? Math.log10 : v => v, tens = v => Math.abs(Math.log10(v) - Math.round(Math.log10(v))) < 1e-9;
  const axis = (lg, a, z, n) => { if (!lg) return nice(a, z, n); const t = logTicks(10 ** a, 10 ** z); return { ticks: t.length > n ? t.filter(tens) : t, step: 0 }; };
  if (!P.length) return h('div', { class: 'er' }, tt('Veri yok'));
  const G = (b.groups || []).map((n, i) => [n, i]).filter(q => P.some(p => (p.g || 0) === q[1]));      // noktası olmayan grup anahtara girmez, renkler yerinde kalır
  if (G.length > 1) root.append(h('div', { class: 'cl' }, G.map(([n, i]) => h('span', { style: { display: 'inline-flex', 'align-items': 'center', gap: '6px' } }, h('i', { class: 'bx', style: { background: color(null, i), 'border-radius': '50%' } }), n))));
  root.append(host((w, H) => {
    const g = s('svg', { width: w, height: H, role: 'img', 'aria-label': b.title || '', tabindex: 0 });
    const ex = (k, r) => { const v = P.map(p => p[k]).concat(r != null ? [r] : [], [...(b.curve || []), ...(b.trails || []).flatMap(t => t.p)].map(c => c[k === 'x' ? 0 : 1])).map(k === 'x' ? LX : LY); let a = Math.min(...v), z = Math.max(...v); const p = (z - a) * .06 || 1; return [a - p, z + p]; };
    const [xa, xz] = ex('x', b.x.ref), [ya, yz] = ex('y', b.y.ref), MB = 36, MT = 18, HH = H - MB - MT;
    const ty = axis(b.ly, ya, yz, Math.max(2, Math.floor(HH / 44))), ly = labels(ty, b.y.f), ML = Math.max(...ly.map(width)) + 10, W = w - ML - 10, tx = axis(b.lx, xa, xz, Math.max(2, Math.floor(W / 80))), lx = labels(tx, b.x.f);
    const sx = v => ML + (LX(v) - xa) / (xz - xa) * W, yy = t => MT + (1 - (t - ya) / (yz - ya)) * HH, sy = v => yy(LY(v));
    ty.ticks.forEach((v, i) => { const y = Math.round(sy(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: 'var(--grid)' }), txt(ML - 6, y + 3.5, ly[i], { 'text-anchor': 'end' })); });
    for (const [i, v] of tx.ticks.entries()) { const x = Math.round(sx(v)) + .5; g.append(s('line', { x1: x, x2: x, y1: MT, y2: MT + HH, stroke: 'var(--grid)' }), txt(x, MT + HH + 14, lx[i], { 'text-anchor': 'middle' })); }
    g.append(txt(ML + W, H - 4, b.x.label + ' →', { 'text-anchor': 'end' }), txt(2, 10, '↑ ' + b.y.label));
    if (b.x.ref != null) g.append(s('line', { x1: sx(b.x.ref), x2: sx(b.x.ref), y1: MT, y2: MT + HH, stroke: 'var(--line2)', 'stroke-width': 1.5 }));
    if (b.y.ref != null) g.append(s('line', { x1: ML, x2: ML + W, y1: sy(b.y.ref), y2: sy(b.y.ref), stroke: 'var(--line2)', 'stroke-width': 1.5 }));
    const id = 'c' + Math.random().toString(36).slice(2), clip = s('clipPath', { id }, s('rect', { x: ML, y: MT, width: W, height: HH }));
    g.append(clip);
    if (b.line) { const [A, B] = b.line; g.append(s('line', { x1: ML, x2: ML + W, y1: yy(A + B * xa), y2: yy(A + B * xz), stroke: 'var(--accent)', 'stroke-width': 2, 'clip-path': `url(#${id})` })); }
    if (b.curve) g.append(s('path', { d: b.curve.map((c, i) => (i ? 'L' : 'M') + sx(c[0]).toFixed(1) + ' ' + sy(c[1]).toFixed(1)).join(''), fill: 'none', stroke: 'var(--ink2)', 'stroke-width': 2 }));
    for (const t of b.trails || []) g.append(s('path', { d: t.p.map((c, i) => (i ? 'L' : 'M') + sx(c[0]).toFixed(1) + ' ' + sy(c[1]).toFixed(1)).join(''), fill: 'none', stroke: color(null, t.g || 0), 'stroke-width': 1.5, opacity: .45, 'clip-path': `url(#${id})` }));
    const small = P.length > 250, corner = (b.quads || []).map(([n, c], i) => { const r = i < 2, x = r ? ML + W - 6 : ML + 6, y = i % 3 ? MT + HH - 7 : MT + 13; g.append(txt(x, y, n, { 'text-anchor': r ? 'end' : 'start', class: 'qd', style: c ? `fill:${color(c)}` : null })); const q = width(n) * 1.15; return [r ? x - q : x, y - 11, r ? x : x + q, y + 4]; });
    for (const p of P) g.append(s('circle', { cx: sx(p.x), cy: sy(p.y), r: p.r || (small ? 3 : 4.5), fill: color(p.c, p.g || 0), stroke: 'var(--panel)', 'stroke-width': small ? 1 : 2 }));
    if (P.length <= 60 || b.labels) names(g, P, sx, sy, [ML, MT - 4, ML + W, MT + HH], corner);
    const ring = s('circle', { r: 7, fill: 'none', stroke: 'var(--ink)', 'stroke-width': 1.5, visibility: 'hidden' }); g.append(ring);
    let cur = null;
    g.addEventListener('pointermove', e => {
      const r = g.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top; let m = 40 ** 2; cur = null;
      for (const p of P) { const d = (sx(p.x) - mx) ** 2 + (sy(p.y) - my) ** 2; if (d < m) { m = d; cur = p; } }
      ring.setAttribute('visibility', cur ? 'visible' : 'hidden'); g.style.cursor = cur?.sym || cur?.cmd ? 'pointer' : '';
      if (!cur) return tip.hide();
      ring.setAttribute('cx', sx(cur.x)); ring.setAttribute('cy', sy(cur.y));
      tip.show(e.clientX, e.clientY, tip.rows([cur.l, cur.n].filter(Boolean).join(' · '), [{ name: b.x.label, value: F.f(cur.x, b.x.f) }, { name: b.y.label, value: F.f(cur.y, b.y.f) }]));
    });
    g.addEventListener('pointerleave', () => { ring.setAttribute('visibility', 'hidden'); tip.hide(); });
    g.addEventListener('click', () => { if (cur?.cmd || cur?.sym) bk.open(cur.cmd || cur.sym + ' ' + (b.fn || 'DES')); });
    return g;
  }, b.h || 340));
  return root;
}

// -- renk karışımı --
const rgb = c => { const m = c.match(/^#(..)(..)(..)$/); return m ? m.slice(1).map(x => parseInt(x, 16)) : (c.match(/\d+/g) || [128, 128, 128]).slice(0, 3).map(Number); };
export function mixer(kind, lo, hi) {
  const flat = rgb(css('--flat')), P = kind === 'seq' ? [rgb(css('--seq0')), rgb(css('--seq1'))] : kind === 'div' ? [rgb(css('--s8')), rgb(css('--s1'))] : [rgb(css('--downf')), rgb(css('--upf'))];
  const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t)), lum = c => { const q = c.map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * q[0] + .7152 * q[1] + .0722 * q[2]; };
  return v => {
    if (!fin(v)) return null;
    let c;
    if (kind === 'seq') c = mix(P[0], P[1], Math.max(0, Math.min(1, (v - lo) / ((hi - lo) || 1))));
    else { const mid = lo < 0 && hi > 0 ? 0 : (lo + hi) / 2, t = v < mid ? (mid - v) / ((mid - lo) || 1) : (v - mid) / ((hi - mid) || 1); c = mix(flat, P[v < mid ? 0 : 1], Math.min(1, t)); }
    return { bg: `rgb(${c})`, ink: lum(c) > .18 ? '#0b0b0b' : '#fff' };
  };
}

export function heat(b, bk) {
  const v = b.v.flat().filter(fin); let lo = b.lo, hi = b.hi;
  if (lo == null) { if (b.scale === 'seq') { lo = Math.min(...v); hi = Math.max(...v); } else { const m = Math.max(...v.map(Math.abs)) || 1; lo = -m; hi = m; } }
  const mx = mixer(b.scale || 'div', lo, hi), nm = c => typeof c === 'object' ? c.v : c, id = c => c?.sym || nm(c);
  const t = h('table', { class: 'hm' }, h('thead', null, h('tr', null, h('th', { class: 'l' }, b.corner || ''), b.cols.map(c => h('th', { 'data-tip': c?.n || null }, nm(c))))),
    h('tbody', null, b.rows.map((r, i) => h('tr', null, h('th', { class: 'l', 'data-tip': r?.n || null }, typeof r === 'object' && r.cmd ? h('button', { class: 'lnk', onclick: () => bk.open(r.cmd) }, r.v) : nm(r)), b.v[i].map((x, j) => {
      const c = mx(x), cmd = b.cmd && x != null ? b.cmd.replace('{r}', id(r)).replace('{c}', id(b.cols[j])) : null;
      return h('td', { style: c ? { background: c.bg, color: c.ink } : {}, 'data-tip': `${nm(r)} · ${nm(b.cols[j])}: ${F.f(x, b.f, b.dec)}${b.tips?.[i]?.[j] ? ' · ' + b.tips[i][j] : ''}`, onclick: cmd ? () => bk.open(cmd) : null, class: cmd ? 'rc' : '' }, F.f(x, b.f, b.dec));
    })))));
  if (b.cmd) rove(t, 'td.rc');
  return fits(h('div', { class: 'tb' }, t));
}
// Sığmayan tablo yana kayar: ilk sütun yerinde durur, sağ kenarın solması devamı olduğunu gösterir. Sığan tablonun başlığı aşağı kaydırınca üstte kalır.
// Ölçü tablonun kendisinden alınır: henüz kaymayan kutu taşanı kırpar (overflow:clip), scrollWidth onu saymaz.
// Az taşan tabloda önce uzun adlar kısalır (tamı ipucunda), yerin elverdiği kadar; 15 harf de yetmiyorsa adlar tam kalır, tablo yana kayar.
const tasar = e => (e.querySelector('table')?.offsetWidth || 0) > e.clientWidth + 2;
const kisalt = e => {
  e.style.removeProperty('--ad');
  if (!e.querySelector('td.nm') || !tasar(e)) return;
  const dar = n => { e.style.setProperty('--ad', n + 'ch'); return tasar(e); };
  let a = 15, b = 60; if (dar(a)) return void e.style.removeProperty('--ad');
  while (b - a > 2) { const m = (a + b) >> 1; if (dar(m)) b = m; else a = m; }
  dar(a);
  for (const q of [...e.querySelectorAll('td.nm:not([data-tip])')].filter(q => q.scrollWidth > q.clientWidth)) q.dataset.tip = q.textContent;
};
const solma = e => e.classList.toggle('ov', e.classList.contains('wide') && e.scrollLeft + e.clientWidth < e.scrollWidth - 2);
// Ölçü hep kaymayan hâliyle alınır: kayan tabloda uzun adlar alt satıra iner ve tablo daralır; o hâliyle ölçülse iki görünüm arasında gidip gelirdi.
export const sigdir = e => {
  const x = e.scrollLeft, hd = e.querySelector('thead')?.rows;
  e.classList.remove('wide'); kisalt(e); e.classList.toggle('wide', tasar(e)); if (x) e.scrollLeft = x;
  if (hd?.length > 1) e.style.setProperty('--h1', [...hd].slice(0, -1).reduce((a, r) => a + r.offsetHeight, 0) + 'px');
  solma(e);
};
const RO = new ResizeObserver(es => { for (const e of es) sigdir(e.target); });
export const fits = e => { RO.observe(e); e.addEventListener('scroll', () => solma(e), { passive: true }); return e; };

// Kareleştirilmiş ağaç harita
function squarify(xs, x, y, w, hh) {
  const out = [], tot = xs.reduce((a, q) => a + q.w, 0), k = w * hh / (tot || 1);
  let i = 0;
  while (i < xs.length && w > 0 && hh > 0) {
    const sd = Math.min(w, hh); let row = [], sum = 0, best = Infinity, j = i;
    for (; j < xs.length; j++) {
      const a = xs[j].w * k, S = sum + a, mx = Math.max(a, ...row), mn = Math.min(a, ...row), r = Math.max(sd * sd * mx / (S * S), S * S / (sd * sd * mn));
      if (r > best) break;
      best = r; row.push(a); sum = S;
    }
    const th = sum / sd; let p = 0;
    row.forEach((a, n) => { const l = a / th; out.push([xs[i + n], ...(w >= hh ? [x, y + p, th, l] : [x + p, y, l, th])]); p += l; });
    if (w >= hh) { x += th; w -= th; } else { y += th; hh -= th; }
    i = j;
  }
  return out;
}
// Haritadaki ad: bir satıra sığmıyorsa ikiye bölünür, o da sığmıyorsa ilk sözcüğü kalır. Dönen: satırlar ve yazı boyu; 8'in altı yazılmaz.
export function fitName(l, w, hh) {
  const sz = (n, k) => Math.min(26, w / (n * .61), hh / k), one = sz(l.length, 2.3), p = l.split(' ');
  if (one >= 10 || p.length < 2) return [[l], one];
  const cut = p.slice(1).map((_, i) => [p.slice(0, i + 1).join(' '), p.slice(i + 1).join(' ')]).sort((a, c) => Math.max(...a.map(x => x.length)) - Math.max(...c.map(x => x.length)))[0];
  const two = Math.min(13, sz(Math.max(...cut.map(x => x.length)), 3.3));
  return two >= 8 && two > one ? [cut, two] : one >= 8 ? [[l], one] : [[p[0] + '…'], Math.min(13, sz(p[0].length + 1, 2.3))];
}
export function tree(b, bk) {
  const xs = b.items.filter(q => q.w > 0), el = h('div', { class: 'tr', style: { height: (b.h || 520) + 'px' } });
  if (!xs.length) return h('div', { class: 'er' }, tt('Veri yok'));
  let w = 0, H = b.h || 520;
  const keys = rove(el, 'div[role=button]'), lo = b.lo ?? -5, hi = b.hi ?? 5, end = v => F.f(v, b.f || 'pct', 0), key = h('div', { class: 'cl rk' });
  const paint = () => {
    const mx = mixer(b.scale || 'dir', lo, hi), G = new Map(); clear(el);
    clear(key).append(h('span', { 'data-tip': tt('Uçların ötesindeki değerler de uçtaki renktedir') }, `${b.cl || tt('Değişim')}: ${end(lo)} `, h('i', { style: { background: `linear-gradient(90deg,${Array.from({ length: 9 }, (_, i) => mx(lo + (hi - lo) * i / 8).bg)})` } }), ` ${end(hi)}`),
      h('span', null, b.wl === '' ? tt('Alanlar eşit') : tt`Alan: ${b.wl || tt('Piyasa değeri')}`));
    for (const q of xs) { if (!G.has(q.g || '')) G.set(q.g || '', []); G.get(q.g || '').push(q); }
    const gs = [...G].map(([g, q]) => ({ g, q: q.sort((a, c) => c.w - a.w), w: q.reduce((a, c) => a + c.w, 0) })).sort((a, c) => c.w - a.w);
    for (const [q, x, y, ww, hh] of squarify(gs, 0, 0, w, H)) {
      const hd = q.g && hh > 34 && ww > 40 ? 15 : 0;
      if (hd) el.append(h('div', { class: 'g', style: { left: x + 'px', top: y + 'px', width: ww - 2 + 'px', height: hd + 'px' }, 'data-tip': `${q.g}: ${F.big(q.w)}` }, q.g));
      for (const [c, cx, cy, cw, chh] of squarify(q.q, x, y + hd, ww - 2, hh - hd - 2)) {
        const k = mx(c.c), [ad, fs] = fitName(c.l, cw - 8, chh), d = h('div', { style: { left: cx + 'px', top: cy + 'px', width: Math.max(0, cw - 1) + 'px', height: Math.max(0, chh - 1) + 'px', padding: cw < 18 || chh < 13 ? 0 : null, background: k ? k.bg : 'var(--raise2)', 'font-size': fs + 'px', ...(k && b.scale === 'seq' ? { color: k.ink, 'text-shadow': k.ink === '#fff' ? null : 'none' } : {}) }, role: 'button', tabindex: -1, 'aria-label': [c.l, c.n, F.f(c.c, b.f || 'pct')].filter(Boolean).join(' · '), onclick: () => bk.open(c.cmd || (c.sym || c.l) + ' ' + (b.fn || 'DES')) });
        if (fs >= 8 && chh > 13) d.append(h('b', null, ad.map((x, i) => i ? [h('br'), x] : x))); const pt = F.f(c.c, b.f || 'pct'), ps = Math.min(Math.max(9, fs * .72), (cw - 9) / (pt.length * .61)); if (fs >= 9 && ps >= 8.5 && chh > fs * (1 + 1.2 * ad.length) + 8) d.append(h('small', { style: { 'font-size': ps + 'px' } }, pt));
        d.addEventListener('pointermove', e => tip.show(e.clientX, e.clientY, tip.rows([c.l, c.n].filter(Boolean).join(' · '), [{ name: b.cl || tt('Değişim'), value: F.f(c.c, b.f || 'pct') }, ...(b.wl === '' ? [] : [{ name: b.wl || tt('Piyasa değeri'), value: F.big(c.w) }]), ...(c.s ? [{ name: '', value: c.s }] : [])])));
        d.addEventListener('pointerleave', tip.hide);
        el.append(d);
      }
    }
    keys();
  };
  // fill: ekranda tek başına duran harita panelin boyunu doldurur
  const size = () => {
    const n = Math.round(el.clientWidth), pb = b.fill && el.closest('.pb');
    if (!n) return;
    const m = pb ? Math.max(b.h || 520, Math.round(pb.clientHeight - (el.getBoundingClientRect().top - pb.getBoundingClientRect().top + pb.scrollTop) - 63 - key.offsetHeight)) : H;
    if (n !== w || Math.abs(m - H) > 2) { w = n; if (m !== H) { H = m; el.style.height = H + 'px'; } paint(); }
  };
  new ResizeObserver(size).observe(el);
  if (b.fill) requestAnimationFrame(() => { const pb = el.closest('.pb'); if (pb) new ResizeObserver(size).observe(pb); });
  return h('div', null, el, key);
}
export function spark(v, w = 72, hh = 16) {
  const q = v.filter(fin); if (q.length < 2) return null;
  const lo = Math.min(...q), hi = Math.max(...q), k = (hi - lo) || 1;
  const d = v.map((x, i) => fin(x) ? [(i / (v.length - 1) * (w - 2) + 1).toFixed(1), (hh - 2 - (x - lo) / k * (hh - 4)).toFixed(1)] : null).filter(Boolean).map((p, i) => (i ? 'L' : 'M') + p.join(' ')).join('');
  return s('svg', { class: 'sk', width: w, height: hh, 'aria-hidden': 'true' }, s('path', { d, fill: 'none', stroke: q[q.length - 1] >= q[0] ? 'var(--up)' : 'var(--down)', 'stroke-width': 1.5 }));
}
