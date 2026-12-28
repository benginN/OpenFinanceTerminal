// Strateji ekranlarının özel parçaları: kural düzenleyicisi (kural), tıklanınca o ayarı deneyen ızgara (izgara), olayın çevresindeki ortalama yol (yol).
import { h, s, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act } from '../core/net.js';
import * as C from '../ui/charts.js';
import * as tip from '../ui/tip.js';
import { toast } from '../ui/toast.js';
import { menu } from '../ui/menu.js';
import { tt } from '../core/dil.js';

export const mount = (root, data, bk) => ({ kural, izgara, yol })[data.t](root, data, bk) || {};
const apply = (bk, giris, cikis, more = {}) => { const P = bk.panel; P.st.p = { ...P.st.p, giris, cikis, ...more }; P.load(); P.app.ws.changed(P, true); };

function kural(root, D, bk) {
  const P = bk.panel; let last;
  const go = () => D.one ? P.setParam('kural', g.value.trim()) : apply(bk, g.value.trim(), c.value.trim());
  const inp = (v, l, ph) => { const e = h('input', { class: 'in grow', style: { color: 'var(--ink)' }, value: v, spellcheck: 'false', autocomplete: 'off', 'aria-label': l, placeholder: ph }); e.addEventListener('keydown', x => { if (x.key === 'Enter') { x.preventDefault(); go(); } }); e.addEventListener('focus', () => { last = e; }); return e; };
  const g = inp(D.giris, D.one ? tt('Olay koşulu') : tt('Alış koşulu'), 'sma(50) > sma(200)'), c = D.one ? null : inp(D.cikis, tt('Satış koşulu'), tt('boşsa alış koşulu bozulunca satılır'));
  last = g;
  const pair = (l, e) => h('div', { class: 'grow', style: { display: 'flex', gap: '6px', alignItems: 'center' } }, h('span', { class: 'mute' }, l), e);      // dar ekranda ad kutusundan kopmasın
  if (D.one) return void root.append(h('div', { class: 'eqs' }, h('div', { class: 'efr' }, h('span', { class: 'mute' }, tt('Olay')), g, h('button', { class: 'bt hot', onclick: go }, tt('Uygula'))), D.err ? h('div', { class: 'warn', role: 'alert' }, D.err) : null));
  const item = r => ({ label: r.n, sub: r.d || [r.g, r.c].filter(Boolean).join(' → '), on: r.g === D.giris && (r.c || '') === D.cikis, run: () => apply(bk, r.g, r.c || '') });
  const hint = h('span', { class: 'mute' }), by = Object.fromEntries(D.fns.flatMap(q => q.f).map(f => [f.n, f]));
  const fn = h('select', { class: 'in', 'aria-label': tt('Ölçü ekle') }, h('option', { value: '' }, tt('Ölçü ekle…')), D.fns.map(q => h('optgroup', { label: q.g }, q.f.map(f => h('option', { value: f.n }, `${f.n} · ${f.d}`)))));
  fn.style.maxWidth = '210px';
  fn.addEventListener('change', () => { const f = by[fn.value]; if (!f) return; const a = last.selectionStart ?? last.value.length, sp = a && !/\s|\($/.test(last.value[a - 1]) ? ' ' : ''; last.setRangeText(sp + f.e, a, last.selectionEnd ?? a, 'end'); hint.textContent = f.d; fn.value = ''; last.focus(); });
  const name = h('input', { class: 'in', placeholder: tt('strateji adı'), style: { width: '140px', color: 'var(--ink)' }, 'aria-label': tt('Strateji adı') });
  const save = () => act('btst_save', { name: name.value, giris: g.value, cikis: c.value }).then(r => { toast(r.msg, 'good'); P.load(); }).catch(e => toast(e.message, 'bad'));
  name.addEventListener('keydown', e => { if (e.key === 'Enter') save(); });
  root.append(h('div', { class: 'eqs' },
    h('div', { class: 'efr' }, h('button', { class: 'bt', onclick: e => menu(e.currentTarget, [{ head: tt('Hazır stratejiler') }, ...D.ready.map(item), ...(D.saved.length ? [{ sep: 1 }, { head: tt('Kayıtlı stratejilerin') }, ...D.saved.map(item)] : [])]) }, tt('Stratejiler ▾')),
      pair(tt('Alış'), g), pair(tt('Satış'), c), h('button', { class: 'bt hot', onclick: go }, tt('Sına'))),
    D.err ? h('div', { class: 'warn', role: 'alert' }, D.err) : null,
    h('div', { class: 'efr' }, fn, hint, h('span', { class: 'sp' }), name, h('button', { class: 'bt', onclick: save }, tt('Kaydet')),
      D.saved.length ? h('button', { class: 'lnk', onclick: e => menu(e.currentTarget, [{ head: tt('Silinecek strateji') }, ...D.saved.map(r => ({ label: r.n, run: () => act('btst_del', { name: r.n }).then(x => { toast(x.msg); P.load(); }) }))]) }, tt('Sil…')) : null)));
}

// Hücreye tıklanınca o iki ayarla özet açılır.
function izgara(root, D, bk) {
  const at = { ...bk, open: q => { const [r, c] = q.split('|'), k = D.rules[D.rows.indexOf(r)]?.[D.cols.indexOf(c)]; if (k) apply(bk, k[0], k[1], { g: 'oz' }); } };
  const t = C.heat({ ...D, cmd: '{r}|{c}' }, at), me = D.cur && t.querySelectorAll('tbody tr')[D.cur[0]]?.children[D.cur[1] + 1];
  if (me) { me.style.outline = '2px solid var(--accent)'; me.style.outlineOffset = '-2px'; }
  root.append(h('h3', null, D.title, D.sub ? h('small', null, D.sub) : null), t, D.note ? h('p', { class: 'bn' }, D.note) : '');
}

// Gün ekseni olaya göredir: 0 olay günü. Koyu bant ortalamanın güven aralığı, açık bant olayların ortadaki yarısıdır.
function yol(root, D, bk) {
  const T = D.d, n = T.length, H = D.h || 290, el = h('div', { class: 'ch', style: { height: H + 'px' } }), st = bk.state || {}; st.off ??= {};
  const S = [{ k: 'mean', n: tt('Ortalama'), col: C.color(1), v: D.mean }, { k: 'med', n: tt('Medyan'), col: C.color(4), v: D.med, dash: 1 }].filter(q => q.v), one = (D.paths || []).map((p, i) => ({ k: 'p' + i, n: p.n, col: S.length ? 'var(--ink3)' : C.color(i % 8 + 1), v: p.v, thin: S.length > 0 }));
  const A = [D.q1 ? { k: tt('orta'), n: tt('Olayların ortadaki yarısı'), lo: D.q1, hi: D.q3, col: 'var(--ink3)', o: .13 } : null, D.band ? { k: 'bant', n: tt('Ortalamanın %95 güven aralığı'), lo: D.mean.map((m, i) => D.band[i] == null ? m : m - D.band[i]), hi: D.mean.map((m, i) => D.band[i] == null ? m : m + D.band[i]), col: C.color(1), o: .28 } : null].filter(Boolean);
  let w = 0;
  const paint = () => {
    const areas = A.filter(q => !st.off[q.k]), ls = [...one, ...S].filter(q => !st.off[q.k]), all = [...areas.flatMap(q => [...q.lo, ...q.hi]), ...ls.flatMap(q => q.v), 0].filter(v => typeof v === 'number');
    let lo = Math.min(...all), hi = Math.max(...all); const pad = (hi - lo) * .06 || 1; lo -= pad; hi += pad;
    const tk = C.nice(lo, hi, 6), lab = tk.ticks.map(v => F.axis(v, 'pct', tk.step)), MR = Math.max(...lab.map(t => t.length * 6.65)) + 12, ML = 8, MT = 16, MB = 22, W = w - ML - MR, HH = H - MT - MB;
    const x = i => ML + i / (n - 1) * W, y = v => MT + (1 - (v - lo) / (hi - lo)) * HH, tx = (a, b, t, o = {}) => { const e = s('text', { x: a, y: b, ...o }); e.textContent = t; return e; };
    const g = s('svg', { width: w, height: H, role: 'img', 'aria-label': D.title, tabindex: 0 }), i0 = T.indexOf(0);
    tk.ticks.forEach((v, i) => { const q = Math.round(y(v)) + .5; g.append(s('line', { x1: ML, x2: ML + W, y1: q, y2: q, stroke: v === 0 ? 'var(--ink3)' : 'var(--grid)' }), tx(ML + W + 6, q + 3.5, lab[i])); });
    const every = [1, 2, 5, 10, 20].find(k => W / (n / k) > 44) || 20;
    T.forEach((t, i) => { if (t % every === 0) g.append(tx(x(i), H - 6, t > 0 ? '+' + t : String(t).replace('-', '−'), { 'text-anchor': i ? 'middle' : 'start' })); });
    if (i0 >= 0) g.append(s('line', { x1: x(i0), x2: x(i0), y1: MT, y2: MT + HH, stroke: 'var(--ink2)', 'stroke-dasharray': '3 3' }), tx(x(i0) + (i0 ? 5 : 5), MT - 4, D.zero || tt('olay günü')));
    for (const q of areas) g.append(s('path', { d: 'M' + q.hi.map((v, i) => `${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join('L') + 'L' + q.lo.map((v, i) => `${x(i).toFixed(1)} ${y(v).toFixed(1)}`).reverse().join('L') + 'Z', fill: q.col, opacity: q.o }));
    for (const q of ls) { let d = ''; q.v.forEach((v, i) => { if (typeof v === 'number') d += `${d ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`; }); g.append(s('path', { d, fill: 'none', stroke: q.col, 'stroke-width': q.thin ? 1 : 2, opacity: q.thin ? .7 : 1, 'stroke-linejoin': 'round', 'stroke-dasharray': q.dash ? '5 4' : null })); }
    const vl = s('line', { y1: MT, y2: MT + HH, stroke: 'var(--ink3)', visibility: 'hidden' }); g.append(vl); let at = i0;
    const show = (i, cx, cy) => {
      at = Math.max(0, Math.min(n - 1, i)); vl.setAttribute('x1', x(at)); vl.setAttribute('x2', x(at)); vl.setAttribute('visibility', 'visible');
      const p = v => F.pct(v, 1, true), r = [...S.filter(q => !st.off[q.k]).map(q => ({ name: q.n, value: p(q.v[at]), color: q.col })), ...areas.map(q => ({ name: q.k === 'bant' ? tt('Güven aralığı') : tt('Ortadaki yarı'), value: `${p(q.lo[at])} … ${p(q.hi[at])}` })), ...one.filter(q => !st.off[q.k]).map(q => ({ name: q.n, value: p(q.v[at]), color: q.thin ? null : q.col }))];
      const bx = g.getBoundingClientRect(); tip.show(cx ?? bx.left + x(at), cy ?? bx.top + MT + 20, tip.rows(T[at] === 0 ? tt('Olay günü') : T[at] < 0 ? tt`Olaydan ${-T[at]} işlem günü önce` : tt`Olaydan ${T[at]} işlem günü sonra`, r));
    };
    const off = () => { vl.setAttribute('visibility', 'hidden'); tip.hide(); };
    g.addEventListener('pointermove', e => show(Math.round((e.clientX - g.getBoundingClientRect().left - ML) / W * (n - 1)), e.clientX, e.clientY));
    g.addEventListener('pointerleave', off); g.addEventListener('blur', off);
    g.addEventListener('keydown', e => { const k = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (k) { e.preventDefault(); e.stopPropagation(); show(at + k); } });
    clear(el).append(g);
  };
  const lg = h('div', { class: 'cl' }), legend = () => {
    clear(lg); if (S.length + A.length + (S.length ? 0 : one.length) > 1) for (const q of [...S, ...A, ...(S.length ? [] : one)]) lg.append(h('button', { 'aria-pressed': String(!st.off[q.k]), onclick: () => { st.off[q.k] = !st.off[q.k]; legend(); if (w) paint(); } }, h('i', { class: q.lo ? 'bx' : '', style: { background: q.col, opacity: q.lo ? q.o * 2 : null } }), q.n));
  };
  legend();
  const ro = new ResizeObserver(() => { const k = Math.round(el.clientWidth); if (k && k !== w) { w = k; paint(); } }); ro.observe(el);
  root.append(h('h3', null, D.title, D.sub ? h('small', null, D.sub) : null), lg, el, D.note ? h('p', { class: 'bn' }, D.note) : '');
  return { destroy() { ro.disconnect(); tip.hide(); } };
}
