// İki parça: getiri eğrisi (GC) ve haber listesi (N; data.kind === 'haber').
// Getiri eğrisi: üstte bugünün ve geçmişin eğrileri, altta her vadedeki değişim (bp). Vade ekseni karekök ölçeklidir;
// düz ölçekte 1 ay ile 2 yıl arası üst üste biner.
// data: {title, note, h, ticks: [[yıl, etiket]], lines: [{n, p: [[yıl, %]], c, dash, smooth}], pts: [{x, y, n, cmd}], chg: [{n, c, p: [[yıl, bp]]}]}
import { h, s, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import * as tip from '../ui/tip.js';
import { color, labels, nice } from '../ui/charts.js';
import { saveCsv, link } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

const fin = v => typeof v === 'number' && isFinite(v);
const txt = (x, y, t, a = {}) => { const e = s('text', { x, y, ...a }); e.textContent = t; return e; };
const width = t => t.length * 6.65;
const X = t => Math.sqrt(t);
// İki nokta arasında doğrusal değer; eğrinin dışında boş
function at(p, t) {
  if (!p.length || t < p[0][0] - 1e-6 || t > p[p.length - 1][0] + 1e-6) return null;
  const i = p.findIndex(q => q[0] >= t - 1e-6); if (i <= 0 || Math.abs(p[i][0] - t) < 1e-6) return p[Math.max(0, i)][1];
  const [a, u] = p[i - 1], [b, v] = p[i]; return u + (v - u) * (t - a) / (b - a);
}

function chart(b, bk) {
  const st = (bk.states ||= {})['egri:' + (b.title || '')] ||= { off: {} };
  const L = (b.lines || []).map((q, i) => ({ ...q, col: color(q.c, i), p: q.p.filter(p => fin(p[0]) && fin(p[1])) })).filter(q => q.p.length);
  const C = (b.chg || []).map((q, i) => ({ ...q, col: color(q.c, i), p: q.p.filter(p => fin(p[1])) })).filter(q => q.p.length), P = (b.pts || []).filter(p => fin(p.x) && fin(p.y));
  if (!L.length) return h('div', { class: 'er' }, tt('Veri yok'));
  const H1 = b.h || 270, H2 = C.length ? 112 : 0, H = H1 + H2, bar = h('div', { class: 'cl' }), el = h('div', { class: 'ch', style: { height: H + 'px' } });
  let w = 0;
  const draw = () => {
    const on = L.filter(q => !st.off[q.n]), ch = C.filter(q => !st.off[q.n]), pp = st.off['#'] ? [] : P;
    const g = s('svg', { width: w, height: H, role: 'img', 'aria-label': b.title || '', tabindex: 0 });
    if (!on.length) { g.append(txt(w / 2, H / 2, tt('Bütün eğriler kapalı'), { 'text-anchor': 'middle' })); return g; }
    const ts = b.ticks.filter(([t]) => on.some(q => at(q.p, t) != null)), ys = [...on.flatMap(q => q.p.map(p => p[1])), ...pp.map(p => p.y)];
    const xs = [...ts.map(t => t[0]), ...on.flatMap(q => [q.p[0][0], q.p[q.p.length - 1][0]]), ...pp.map(p => p.x)], xa = X(Math.min(...xs)), xz = X(Math.max(...xs));
    let ya = Math.min(...ys), yz = Math.max(...ys); const py = (yz - ya) * .1 || .2; ya -= py; yz += py;
    const cs = ch.flatMap(q => q.p.map(p => p[1])), ca = Math.min(0, ...cs), cz = Math.max(0, ...cs), cp = (cz - ca) * .12 || 1;
    const MT = 10, MB = 22, HH = H1 - MT - MB, ty = nice(ya, yz, Math.max(2, Math.floor(HH / 42))), lab = labels(ty, 'n2'), tc = nice(ca - cp, cz + cp, 3), lc = labels(tc, 'n0');
    const ML = Math.max(...[...lab, ...(H2 ? lc : [])].map(width), 20) + 10, pad = 26, W = w - ML - 8;
    const sx = t => ML + pad + (xz > xa ? (X(t) - xa) / (xz - xa) : .5) * (W - 2 * pad), sy = v => MT + (1 - (v - ya) / (yz - ya)) * HH, Y0 = H1 + 14, HC = H2 - 24, sc = v => Y0 + (1 - (v - ca + cp) / (cz - ca + 2 * cp)) * HC;
    ty.ticks.forEach((v, i) => { const y = Math.round(sy(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: 'var(--grid)' }), txt(ML - 6, y + 3.5, lab[i], { 'text-anchor': 'end' })); });
    let last = -99;
    for (const [t, n] of ts) { const x = sx(t), tw = width(n); g.append(s('line', { x1: x, x2: x, y1: MT, y2: MT + HH, stroke: 'var(--grid)' })); if (x - tw / 2 > last + 3) { g.append(txt(x, MT + HH + 15, n, { 'text-anchor': 'middle' })); last = x + tw / 2; } }
    if (H2 && ch.length) {
      tc.ticks.forEach((v, i) => { const y = Math.round(sc(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: y, y2: y, stroke: v === 0 ? 'var(--line2)' : 'var(--grid)' }), txt(ML - 6, y + 3.5, lc[i], { 'text-anchor': 'end' })); });
      const gap = ts.length > 1 ? Math.min(...ts.slice(1).map((t, i) => sx(t[0]) - sx(ts[i][0]))) : 60, bw = Math.max(2, Math.min(12, (gap - 6) / ch.length - 2));
      ch.forEach((q, k) => { for (const [t, v] of q.p) { const x = sx(t) + (k - ch.length / 2) * (bw + 2) + 1, y = sc(Math.max(v, 0)); g.append(s('rect', { x, y, width: bw, height: Math.max(1, Math.abs(sc(v) - sc(0))), rx: 1.5, fill: q.col })); } });
      g.append(txt(ML + W, H - 1, tt('Bugün ile fark, bp'), { 'text-anchor': 'end' }));
    }
    for (const p of pp) g.append(s('circle', { cx: sx(p.x), cy: sy(p.y), r: 3.5, fill: 'var(--ink3)', stroke: 'var(--panel)', 'stroke-width': 1 }));
    for (const q of [...on].reverse()) {
      g.append(s('path', { d: q.p.map((c, i) => (i ? 'L' : 'M') + sx(c[0]).toFixed(1) + ' ' + sy(c[1]).toFixed(1)).join(''), fill: 'none', stroke: q.col, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-dasharray': q.dash ? '5 4' : null }));
      if (!q.smooth) for (const c of q.p) g.append(s('circle', { cx: sx(c[0]), cy: sy(c[1]), r: 3, fill: q.col, stroke: 'var(--panel)', 'stroke-width': 1 }));
    }
    const vl = s('line', { y1: MT, y2: H - (H2 ? 10 : MB), stroke: 'var(--ink3)', visibility: 'hidden' }), dots = on.map(q => s('circle', { r: 4.5, fill: q.col, stroke: 'var(--panel)', 'stroke-width': 2, visibility: 'hidden' })), ring = s('circle', { r: 7, fill: 'none', stroke: 'var(--ink)', 'stroke-width': 1.5, visibility: 'hidden' });
    g.append(vl, ...dots, ring);
    let cur = null, ki = null;
    const off = () => { for (const e of [vl, ring, ...dots]) e.setAttribute('visibility', 'hidden'); cur = null; tip.hide(); };
    const show = (i, cx, cy) => {
      const [t, n] = ts[i], x = sx(t), r = [];
      ring.setAttribute('visibility', 'hidden'); vl.setAttribute('visibility', 'visible'); vl.setAttribute('x1', x); vl.setAttribute('x2', x);
      on.forEach((q, k) => { const v = at(q.p, t); dots[k].setAttribute('visibility', v == null ? 'hidden' : 'visible'); if (v == null) return; dots[k].setAttribute('cx', x); dots[k].setAttribute('cy', sy(v)); const c = ch.find(o => o.n === q.n)?.p.find(p => p[0] === t); r.push({ name: q.n, value: F.f(v, 'pc', 2) + (c ? `  (${F.f(c[1], 'bp')})` : ''), color: q.col }); });
      tip.show(cx, cy, tip.rows(tt`${n} vade`, r));
    };
    g.addEventListener('pointermove', e => {
      const bx = g.getBoundingClientRect(), mx = e.clientX - bx.left, my = e.clientY - bx.top; let m = 12 ** 2; cur = null;
      for (const p of pp) { const d = (sx(p.x) - mx) ** 2 + (sy(p.y) - my) ** 2; if (d < m) { m = d; cur = p; } }
      g.style.cursor = cur?.cmd ? 'pointer' : '';
      if (cur) { for (const q of [vl, ...dots]) q.setAttribute('visibility', 'hidden'); ring.setAttribute('visibility', 'visible'); ring.setAttribute('cx', sx(cur.x)); ring.setAttribute('cy', sy(cur.y)); return tip.show(e.clientX, e.clientY, tip.rows(cur.n, [{ name: tt('Vadeye kalan yıl'), value: F.f(cur.x, 'n1') }, { name: tt('Getiri'), value: F.f(cur.y, 'pc', 2) }])); }
      if (!ts.length || mx < ML - 10) return off();
      let k = 0; ts.forEach((t, i) => { if (Math.abs(sx(t[0]) - mx) < Math.abs(sx(ts[k][0]) - mx)) k = i; });
      ki = k; show(k, e.clientX, e.clientY);
    });
    g.addEventListener('pointerleave', off); g.addEventListener('blur', off);
    g.addEventListener('click', () => { if (cur?.cmd) bk.open(cur.cmd); });
    g.addEventListener('keydown', e => { const k = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (!k || !ts.length) return; e.preventDefault(); e.stopPropagation(); ki = Math.max(0, Math.min(ts.length - 1, (ki ?? -1) + k)); const bx = g.getBoundingClientRect(); show(ki, bx.left + sx(ts[ki][0]), bx.top + MT + 20); });
    return g;
  };
  const paint = () => { if (w) { tip.hide(); clear(el).append(draw()); } };
  const legend = () => {
    clear(bar);
    const bt = (k, n, st0) => h('button', { 'aria-pressed': String(!st.off[k]), onclick: () => { st.off[k] = !st.off[k]; legend(); paint(); } }, h('i', { style: st0 }), n);
    if (L.length + (P.length ? 1 : 0) > 1) for (const q of L) bar.append(bt(q.n, q.n, { background: q.dash ? `repeating-linear-gradient(90deg,${q.col} 0 4px,transparent 4px 7px)` : q.col }));
    if (P.length) bar.append(bt('#', b.pn || tt('Tahviller'), { background: 'var(--ink3)', width: '8px', height: '8px', 'border-radius': '50%' }));
    bar.hidden = !bar.childNodes.length;
  };
  const ro = new ResizeObserver(() => { const n = Math.round(el.clientWidth); if (el.isConnected && n && n !== w) { w = n; paint(); } });
  ro.observe(el); legend();
  return { el: h('div', null, bar, el), stop: () => ro.disconnect() };
}

// Haber listesi: aynı olayın bütün kaynakları tek satırda, her kaynak kendi haberine bağlı.
// data: {kind: 'haber', title, note, empty, limit, days, cmd (başlıktaki “Hepsi” düğmesinin komutu), items: [{ts: ilk yazıldığı an, st: saati bilinmiyor, son: en yenisi, t: başlık, u: adres, s: [[kaynak, adres]], y: [[kod, komut]], g: işlem günü}],
//        gun: {işlem günü: {p: değişim, z: olağanın katı, bu: o günden beri}}, f: değişimin biçimi, gizli: [{ts, t, u, s, r: elenme nedeni}], gizlin: elenen sayısı}
const out = (u, t, cls) => /^https?:\/\//i.test(u || '') ? h('a', { class: cls, href: u, target: '_blank', rel: 'noopener noreferrer' }, t) : h('span', { class: cls }, t);        // adres dışarıdan geliyor
const oyna = (v, f) => h('b', { class: F.tone(v, f) }, F.f(v, f));
function gunBasi(g, d) {
  if (!g) return tt('Son kapanıştan sonra');
  const q = d.gun[g];
  return !q ? F.dayLong(g) : [F.dayLong(g), ' · ', oyna(q.p, d.f), q.z ? ' ' + tt`olağanın ${F.num(q.z, 1)} katı` : '', q.bu != null ? [' · ', tt('o günden beri'), ' ', oyna(q.bu, d.f)] : ''];
}
function news(el, d, bk) {
  const st = (bk.states ||= {})['haber:' + d.title] ||= {}, box = h('div'), gz = d.gizli?.length ? h('div') : null;
  const satir = (q, zaman, on, tag) => h('div', { class: 'it' }, zaman, h('div', null, on, out(q.u, q.t, 'ti'), h('span', { class: 'tg' }, ' ', tag)));
  const paint = () => {
    clear(box);
    const n = st.all ? d.items.length : Math.min(d.limit || 60, d.items.length); let day;
    if (!d.items.length) box.append(h('div', { class: 'er' }, d.empty || tt('Haber yok')));
    for (const q of d.items.slice(0, n)) {
      const t = F.tday(q.ts), g = d.gun ? q.g : t;
      if (d.days !== false && g !== day) { day = g; box.append(h('div', { class: 'mute hg' }, d.gun ? gunBasi(g, d) : g === F.today() ? tt('Bugün') : F.dayLong(g))); }
      const src = q.s.length > 1 ? [h('b', { style: { color: 'var(--accent)', 'font-weight': 600 } }, tt`${q.s.length} kaynak`), ' ', q.s.slice(0, 8).map(([a, u], i) => [i ? ' · ' : '', out(u, a, 'lnk')]), q.s.length > 8 ? ' …' : ''] : q.s[0]?.[0];
      const ay = d.days === false ? t !== F.today() : d.gun ? t !== g : false;                // satırın üstünde yazan günden başka bir günde çıkmışsa günü de yazılır
      box.append(satir(q, h('time', { title: q.st ? tt`${F.dg(q.ts)}, saati bilinmiyor` : q.son ? tt`İlk ${F.dt(q.ts)}, son ${F.dt(q.son)}` : F.dt(q.ts) }, q.st ? ay ? F.short(t) : '' : d.days === false && ay ? F.short(t) : ay ? F.short(t) + ' ' + F.time(q.ts) : F.time(q.ts)), (q.y || []).map(([a, c]) => [link(bk, c, a), ' ']), src));
    }
    if (n < d.items.length) box.append(h('button', { class: 'more', onclick: () => { st.all = true; paint(); } }, tt`Tümünü göster (${d.items.length})`));
  };
  const elenen = () => {
    clear(gz).append(h('button', { class: 'more', style: { 'padding-left': 0 }, 'aria-expanded': String(!!st.gz), onclick: () => { st.gz = !st.gz; elenen(); gz.querySelector('button').focus(); } }, st.gz ? tt('Elenenleri gizle') : tt`${d.gizlin} yazı elendi, göster`));
    if (!st.gz) return;
    const say = {};
    for (const q of d.gizli) say[q.r] = (say[q.r] || 0) + 1;
    gz.append(h('p', { class: 'bn' }, Object.entries(say).sort((a, b) => b[1] - a[1]).map(([r, n]) => `${r} ${n}`).join(' · ')), ...d.gizli.map(q => satir(q, h('time', { title: F.dt(q.ts) }, F.dt(q.ts)), null, `${q.r} · ${q.s[0]?.[0] || ''}`)), h('p', { class: 'bn' }, tt('Buraya kadar elenenler.')));
  };
  paint(); if (gz) elenen();
  const csv = () => saveCsv(d.title || tt('haberler'), [tt('Zaman'), tt('Başlık'), tt('Kaynak sayısı'), tt('Kaynaklar'), tt('Adres')], d.items.map(q => [F.duz(F.tday(q.ts)) + ' ' + F.time(q.ts), q.t, q.s.length, q.s.map(x => x[0]).join(', '), q.u]));
  el.append(h('h3', null, d.title || '', d.sub ? h('small', null, d.sub) : null, h('span', { class: 'sp0' }), d.cmd ? h('button', { 'data-tip': d.cmd, onclick: () => bk.open(d.cmd) }, tt('Hepsi')) : null, d.items.length ? h('button', { onclick: csv }, 'CSV') : null), ...(gz ? [gz] : []), box);
  if (d.note) el.append(h('p', { class: 'bn' }, d.note));
  return {};
}

export function mount(el, data, bk) {
  if (data.kind === 'haber') return news(el, data, bk);
  const c = chart(data, bk), T = data.ticks || [], L = data.lines || [], C = data.chg || [];
  const csv = () => saveCsv(data.title || tt('eğri'), [tt('Vade'), ...L.map(q => q.n), ...C.map(q => tt`${q.n}, fark bp`)], T.map(([t, n]) => [n, ...L.map(q => at(q.p, t)), ...C.map(q => q.p.find(p => p[0] === t)?.[1] ?? null)]));
  el.append(h('h3', null, data.title || '', data.sub ? h('small', null, data.sub) : null, h('span', { class: 'sp0' }), h('button', { onclick: csv }, 'CSV')), c.el || c);
  if (data.note) el.append(h('p', { class: 'bn' }, data.note));
  return { destroy: () => c.stop?.() };
}
