// Opsiyon zinciri ve kazanç grafiği kurucusu. Zincirdeki fiyata tıklanınca o opsiyon stratejiye eklenir.
// data: bt/fn/vadeli.py _panel(). Fiyatlar bir birim dayanak için; kâr ve zarar sözleşme büyüklüğüyle çarpılmış TL.
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { link, saveCsv } from '../ui/blocks.js';
import { fits, sigdir } from '../ui/charts.js';
import { xy } from './tahvil.js';
import { tt } from '../core/dil.js';

// --- hesap (tarayıcı gerektirmez) ---------------------------------------------------------------------------
export function cdf(x) {
  const t = 1 / (1 + .2316419 * Math.abs(x)), p = .3989422804014327 * Math.exp(-x * x / 2) * t * (.31938153 + t * (-.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  return x > 0 ? 1 - p : p;
}
// Black-76; bt/model/stats.py black(fut=True) ile aynı. t yıl, teta takvim günü, vega 1 puan için.
export function black(cp, f, k, t, v, r) {
  const w = cp === 'C' ? 1 : -1;
  if (!(t > 0) || !(v > 0) || !(f > 0)) return { px: Math.max(0, w * (f - k)) * Math.exp(-r * Math.max(t, 0)), delta: w * (f - k) > 0 ? w : 0, gamma: 0, theta: 0, vega: 0 };
  const df = Math.exp(-r * t), sq = v * Math.sqrt(t), d1 = (Math.log(f / k) + v * v * t / 2) / sq, d2 = d1 - sq, n = .3989422804014327 * Math.exp(-d1 * d1 / 2), px = w * df * (f * cdf(w * d1) - k * cdf(w * d2));
  return { px, delta: w * df * cdf(w * d1), gamma: df * n / (f * sq), theta: (r * px - f * df * n * v / (2 * Math.sqrt(t))) / 365, vega: f * df * n * Math.sqrt(t) / 100 };
}
const by = (D, e) => D.exp.find(x => x.e === e);
// Vadeli fiyat spotla birlikte oynar; aradaki taşıma kalan güne göre azalır
const fwd = (D, x, S, n) => S * (x.F / D.spot) ** ((x.n - n) / x.n);
// Bacak: {q: ±adet, y: C|P|F|S, e: vade, k: kullanım, p: giriş fiyatı, v: oynaklık}. n gün sonra spot S iken toplam kâr, TL.
export function value(D, L, S, n) {
  let v = 0; S = Math.max(S, 1e-9);
  for (const l of L) {
    const x = by(D, l.e);
    if (l.y === 'S') v += l.q * (S - l.p);
    else if (l.y === 'F') v += l.q * (fwd(D, x, S, Math.min(n, x.n)) - l.p);
    else v += l.q * (black(l.y, fwd(D, x, S, Math.min(n, x.n)), l.k, Math.max(0, x.n - n) / 365, l.v, x.r).px - l.p);
  }
  return v * D.size;
}
// Vade sonu özeti: ilk biten vadede başabaşlar, en çok kazanç ve kayıp, kârda bitme olasılığı
export function solve(D, L) {
  const E = L.filter(l => l.y !== 'S').map(l => by(D, l.e)), x = E.sort((a, b) => a.n - b.n)[0] || D.exp[0], n = x.n, one = E.every(q => q.n === n);
  const ks = L.filter(l => l.k).map(l => l.k), top = Math.max(D.spot, ...ks) * 3, f = S => value(D, L, S, n), g = new Set([0, ...ks, D.spot, top]);
  if (!one) for (let i = 1; i < 600; i++) g.add(top * i / 600);
  const X = [...g].sort((a, b) => a - b), V = X.map(f), be = [];
  for (let i = 1; i < X.length; i++) if (V[i - 1] === 0 ? i > 1 && V[i - 2] * V[i] < 0 : V[i - 1] * V[i] < 0) {
    let a = X[i - 1], b = X[i], u = V[i - 1]; for (let j = 0; j < 60 && b - a > 1e-9 * b; j++) { const m = (a + b) / 2, q = f(m); if (q === 0) { a = b = m; break; } if (q * u < 0) b = m; else { a = m; u = q; } } be.push((a + b) / 2);
  }
  const slope = L.reduce((s, l) => s + (l.y === 'P' ? 0 : l.q), 0), s = x.atm * Math.sqrt(n / 365), pr = S => S <= 0 ? 0 : cdf((Math.log(S / x.F) + s * s / 2) / s), cuts = [0, ...be, Infinity]; let p = 0;
  for (let i = 1; i < cuts.length; i++) { const a = cuts[i - 1], b = cuts[i], m = b === Infinity ? (a || D.spot) * 1.5 : (a + b) / 2; if (f(m) > 0) p += (b === Infinity ? 1 : pr(b)) - pr(a); }
  // En uçta eğim artıysa kazanç, eksiyse kayıp sınırsızdır
  return { n, e: x.e, one, be, max: slope > 1e-9 ? Infinity : Math.max(...V), min: slope < -1e-9 ? -Infinity : Math.min(...V), prob: s > 0 ? p : null };
}
export function greeks(D, L) {
  const g = { delta: 0, theta: 0, vega: 0 };
  for (const l of L) {
    const x = by(D, l.e);
    if (l.y === 'S') g.delta += l.q; else if (l.y === 'F') g.delta += l.q * x.F / D.spot;
    else { const b = black(l.y, x.F, l.k, x.n / 365, l.v, x.r); g.delta += l.q * b.delta * x.F / D.spot; g.theta += l.q * b.theta; g.vega += l.q * b.vega; }
  }
  for (const k in g) g[k] *= D.size;
  return g;
}

// --- hazır stratejiler ---------------------------------------------------------------------------------------
const PRE = [
  ['al', tt('Alım opsiyonu'), tt('Yükselişten kazanır; kayıp en çok ödenen primdir'), z => [[1, 'C', z.k0]]],
  ['sat', tt('Satım opsiyonu'), tt('Düşüşten kazanır; kayıp en çok ödenen primdir'), z => [[1, 'P', z.k0]]],
  ['boga', tt('Boğa yayılımı'), tt('Sınırlı yükseliş: bir alım opsiyonu alınır, daha yüksek fiyatlısı satılır. Ucuzdur, kazancı da sınırlıdır'), z => [[1, 'C', z.k0], [-1, 'C', z.u1]]],
  ['ayi', tt('Ayı yayılımı'), tt('Sınırlı düşüş: bir satım opsiyonu alınır, daha düşük fiyatlısı satılır'), z => [[1, 'P', z.k0], [-1, 'P', z.d1]]],
  ['pergel', tt('Pergel'), tt('Yönü belirsiz sert hareket: aynı fiyattan bir alım, bir satım opsiyonu alınır'), z => [[1, 'C', z.k0], [1, 'P', z.k0]]],
  ['canak', tt('Çanak'), tt('Yönü belirsiz çok sert hareket: iki uçtan birer opsiyon alınır. Pergelden ucuz, başabaşı daha uzak'), z => [[1, 'P', z.d1], [1, 'C', z.u1]]],
  ['kelebek', tt('Kelebek'), tt('Fiyat vade sonunda ortada kalırsa kazanır; kayıp ödenen primle sınırlıdır'), z => [[1, 'C', z.d1], [-2, 'C', z.k0], [1, 'C', z.u1]]],
  ['kondor', tt('Kondor'), tt('Fiyat geniş bir aralıkta kalırsa prim kazandırır; kayıp uçlarda sınırlıdır'), z => [[1, 'P', z.d2], [-1, 'P', z.d1], [-1, 'C', z.u1], [1, 'C', z.u2]]],
  ['koru', tt('Koruyucu satım'), tt('Eldeki varlığı düşüşe karşı sigortalar'), z => [[1, 'V'], [1, 'P', z.d1]]],
  ['ortulu', tt('Örtülü alım satışı'), tt('Eldeki varlığa karşı alım opsiyonu satılır: prim kazandırır, yükselişin üstünden vazgeçilir'), z => [[1, 'V'], [-1, 'C', z.u1]]],
];
// Kullanım fiyatları: ortada (k0) vadeliye en yakın, yanlarda (u1, d1, u2, d2) yarım ve bir standart sapma uzaktakiler. need: {ad: 'C'|'P'|'CP'}; o tarafta fiyatı olmayan seçilmez, bulunamayan undefined kalır
export function strikes(x, need = {}) {
  const near = (n, t, ok) => x.rows.filter(r => [...(need[n] || '')].every(y => r[y === 'C' ? 1 : 2]?.[1]) && ok(r[0])).map(r => r[0]).sort((a, b) => Math.abs(a - t) - Math.abs(b - t))[0];
  const k0 = near('k0', x.F, () => true), s = (x.atm || .3) * Math.sqrt(x.n / 365), at = q => x.F * Math.exp(q * s), u1 = near('u1', at(.6), k => k > k0), d1 = near('d1', need.d1 === 'C' && u1 ? 2 * k0 - u1 : at(-.6), k => k < k0);
  return { k0, u1, d1, u2: near('u2', at(1.3), k => k > u1), d2: near('d2', at(-1.3), k => k < d1) };
}
// Stratejinin bacakları; bir kullanım fiyatı bulunamazsa null
export function plan(x, id) {
  const f = PRE.find(p => p[0] === id)[3], need = {};
  for (const [, y, n] of f({ k0: 'k0', u1: 'u1', d1: 'd1', u2: 'u2', d2: 'd2' })) if (n && !(need[n] || '').includes(y)) need[n] = (need[n] || '') + y;
  const L = f(strikes(x, need)); return L.some(([, y, k]) => y !== 'V' && k == null) ? null : L;
}

const YON = { C: tt('Alım'), P: tt('Satım'), F: tt('Vadeli'), S: tt('Spot') };
const TXT = v => v === Infinity ? tt('sınırsız') : v === -Infinity ? tt('sınırsız') : F.sgn(v, 0) + ' ' + F.TL;

export function mount(el, D, bk) {
  D.spot ??= D.exp[0]?.F;
  const st = (bk.states ||= {})['ops:' + D.u] ||= { L: null, pre: 'pergel', view: 'oz', side: 1, all: false }, dec = D.exp.some(x => x.rows.some(r => !Number.isInteger(r[0]))) ? 2 : 0, kf = k => F.num(k, dec), X = by(D, D.e) || D.exp[0];
  const pdec = D.scale > 1 ? 1 : 2, qp = p => p == null ? F.NONE : F.num(p * D.scale, pdec), opt = (y, e, k) => by(D, e)?.rows.find(r => r[0] === k)?.[y === 'C' ? 1 : 2];
  const leg = (q, y, e, k, p) => {
    const x = by(D, e) || X;
    if (y === 'V') y = D.share ? 'S' : 'F';
    if (y === 'S') return { q, y, e: x.e, k: null, p: p ?? D.spot, v: null };
    if (y === 'F') return { q, y, e: x.e, k: null, p: p ?? x.F, v: null };
    const o = opt(y, x.e, k), v = o?.[3] || x.atm || .3; return { q, y, e: x.e, k, p: p ?? o?.[1] ?? black(y, x.F, k, x.n / 365, v, x.r).px, v };   // zincirde fiyatı yoksa paraya yakın oynaklıkla hesaplanır
  };
  // O vadede ve o yönde fiyatı olan en yakın kullanım fiyatı
  const fit = (y, e, k) => by(D, e).rows.filter(r => r[y === 'C' ? 1 : 2]?.[1]).map(r => r[0]).sort((a, b) => Math.abs(a - k) - Math.abs(b - k))[0] ?? k;
  const preset = id => { st.pre = id; st.touched = false; st.e = X.e; st.L = (plan(X, id) || []).map(([q, y, k]) => leg(q, y, X.e, k)); };
  const sig = JSON.stringify(D.legs || []);
  if (D.legs?.length && st.sig !== sig) { st.L = D.legs.map(([q, y, e, k]) => leg(q, y, e, k)); st.pre = ''; st.touched = true; }
  st.sig = sig;
  // Vade değişince dokunulmamış hazır strateji yeni vadeye taşınır; biten vadeli bacaklar düşer
  if (st.L) st.L = st.L.filter(l => by(D, l.e));
  if (!st.L?.length && !st.touched || st.pre && !st.touched && st.e !== X.e) preset(st.pre || 'pergel');
  const seg = (items, cur, set, label) => h('span', { class: 'seg', role: 'group', 'aria-label': label }, items.map(([v, n, t]) => h('button', { 'aria-pressed': String(v === cur), 'data-tip': t, onclick: () => set(v) }, n)));

  const left = h('section', { class: 'bk' }), right = h('section', { class: 'bk' });
  el.append(h('div', { class: 'rw', style: { '--gc': 'minmax(0,1.15fr) minmax(0,1fr)' } }, left, right));

  // --- zincir ---
  const COL = {
    oz: [[tt('AP'), 10, v => F.num(v, 0), tt('Açık pozisyon: kapanmamış sözleşme sayısı')], [tt('Adet'), 9, v => F.num(v, 0), tt('Son bültende işlem gören sözleşme')], [tt('Delta'), 4, v => F.num(v, 2), tt('Dayanak 1 birim artınca opsiyon fiyatının yaklaşık değişimi')], [tt('Oynaklık'), 3, v => v == null ? F.NONE : F.pct(v * 100, 1), tt('Örtük oynaklık: opsiyon fiyatının dayanağa biçtiği yıllık oynaklık. Tıklayınca sözleşmenin sayfası açılır')]],
    duy: [[tt('Vega'), 7, v => F.num(v * D.size, 1), tt('Oynaklık 1 puan artarsa bir sözleşme kaç TL artar')], [tt('Teta'), 6, v => F.num(v * D.size, 1), tt('Bir günde eriyen değer, sözleşme başına TL')], [tt('Gama'), 5, v => F.num(v * D.spot * .01, 3), tt('Dayanak %1 oynarsa delta kaç oynar')], [tt('Olasılık'), 8, v => F.pct(v * 100, 0), tt('Vade sonunda kullanım değeri kalma olasılığı; piyasanın biçtiği oynaklıkla')], [tt('Delta'), 4, v => F.num(v, 2), tt('Dayanak 1 birim artınca opsiyon fiyatının yaklaşık değişimi')]],
  };
  function chain() {
    const C = COL[st.view], all = X.rows, i0 = all.reduce((m, r, i) => Math.abs(r[0] - X.F) < Math.abs(all[m][0] - X.F) ? i : m, 0), rows = st.all || all.length <= 23 ? all : all.slice(Math.max(0, i0 - 11), i0 + 12);
    const th = (n, t, c) => h('th', { class: c, 'data-tip': t, style: { cursor: t ? 'help' : 'default' } }, n);
    const cell = (o, [n, i, f], itm) => {
      const v = o?.[i], bad = o && v == null && (n === tt('Oynaklık'));
      return h('td', { style: itm ? { background: 'var(--raise)' } : {}, 'data-tip': bad ? tt('Uzlaşma fiyatı, hemen kullanılsa elde edilecek değerin altında; oynaklık çözülemez') : null }, v == null ? F.NONE : n === tt('Oynaklık') ? link(bk, `${o[0]} OMON`, f(v)) : f(v));
    };
    const price = (o, y, k, itm) => h('td', { style: itm ? { background: 'var(--raise)' } : {} }, o?.[1] ? h('button', { 'aria-label': tt`${kf(k)} ${YON[y]} ${qp(o[1])} ekle`, 'data-tip': tt`Bir günlük değişim ${F.pct(o[2], 1, true)}. Tıklayınca stratejiye ${st.side > 0 ? tt('alınan') : tt('satılan')} olarak eklenir`, onclick: () => push(leg(st.side, y, X.e, k)) }, qp(o[1])) : F.NONE);
    const body = rows.map(r => {
      const [k, c, p] = r, a = k < X.F, b = k > X.F;
      return h('tr', { class: r === all[i0] ? 'hl' : '' }, C.map(q => cell(c, q, a)), price(c, 'C', k, a), h('td', { class: 'mc' }, kf(k)), price(p, 'P', k, b), C.slice().reverse().map(q => cell(p, q, b)));
    });
    const csv = () => saveCsv(`${D.code}-zincir-${X.e}`, [tt('Alım kodu'), ...COL.oz.map(q => tt('Alım') + ' ' + q[0]), tt('Alım'), tt('Kullanım'), tt('Satım'), ...COL.oz.map(q => tt('Satım') + ' ' + q[0]), tt('Satım kodu')], X.rows.map(([k, c, p]) => [c?.[0], ...COL.oz.map(q => c?.[q[1]]), c?.[1], k, p?.[1], ...COL.oz.map(q => p?.[q[1]]), p?.[0]]));
    const T = h('table', null, h('thead', null, h('tr', null, h('th', { class: 'ust', colspan: C.length + 1 }, tt('Alım opsiyonu')), h('th', { class: 'mc ns' }), h('th', { class: 'ust', colspan: C.length + 1 }, tt('Satım opsiyonu'))),
      h('tr', null, C.map(q => th(q[0], q[3])), th(tt('Uzlaşma'), D.scale > 1 ? tt`${F.num(D.scale, 0)} birim dayanak için, TL` : tt('Bir birim dayanak için, TL')), h('th', { class: 'mc ns' }, tt('Kullanım')), th(tt('Uzlaşma'), ''), C.slice().reverse().map(q => th(q[0], q[3])))), h('tbody', null, body));
    const box = fits(h('div', { class: 'tb mid' }, T));
    if (C.length > 4) for (const x of T.querySelectorAll('th,td')) x.style.paddingInline = '4px';
    clear(left).append(h('h3', null, tt('Zincir'), h('small', null, tt`${F.date(X.e)} · ${X.n} gün · vadeli ${F.px(X.F)}`), h('span', { class: 'sp0' }), h('button', { onclick: csv }, 'CSV')),
      h('div', { class: 'cl' }, seg([['oz', tt('Özet')], ['duy', tt('Duyarlılıklar')]], st.view, v => { st.view = v; chain(); }, tt('Sütunlar')), h('span', { 'data-tip': tt('Zincirdeki bir fiyata tıklayınca opsiyon, yandaki denemeye bu yönle eklenir. Emir gönderilmez') }, tt('Fiyata tıklayınca')), seg([[1, tt('Alınan')], [-1, tt('Satılan')]], st.side, v => { st.side = v; chain(); }, tt('Eklenecek yön')),
        all.length > 23 ? h('button', { class: 'lnk', onclick: () => { st.all = !st.all; chain(); } }, st.all ? tt('Yalnız yakın fiyatlar') : tt`Bütün fiyatlar (${all.length})`) : null),
      box,
      h('p', { class: 'bn' }, tt('Koyu zemin: hemen kullanılsa değeri olan taraf. Renkli satır: vadeliye en yakın kullanım fiyatı.')));
    requestAnimationFrame(() => { sigdir(box); box.scrollLeft = (box.scrollWidth - box.clientWidth) / 2; });      // dar ekranda ortadan başlar: iki tarafın fiyatı görünür
  }

  // --- kurucu ---
  const legs = fits(h('div', { class: 'tb' })), res = h('div'), push = l => { const same = st.L.find(q => q.y === l.y && q.e === l.e && q.k === l.k); if (same) { same.q += l.q; if (!same.q) st.L.splice(st.L.indexOf(same), 1); } else st.L.push(l); st.touched = true; st.pre = ''; build(); };
  const sel = (ops, cur, set, label) => { const e = h('select', { class: 'in', 'aria-label': label, onchange: () => set(e.value) }, ops.map(([v, n]) => h('option', { value: v, selected: String(v) === String(cur) }, n))); return e; };
  const num = (v, set, label, w) => { const e = h('input', { class: 'in', value: v, inputmode: 'decimal', 'aria-label': label, style: { width: w + 'px', 'text-align': 'right' }, oninput: () => { const x = F.parse(e.value); if (x != null) { set(x); st.touched = true; result(); } }, onkeydown: k => k.stopPropagation() }); return e; };
  function legRow(l, i) {
    const x = by(D, l.e), re = () => { st.touched = true; st.pre = ''; build(); }, reprice = () => { Object.assign(l, leg(l.q, l.y, l.e, l.k)); re(); };
    const ks = l.y === 'C' || l.y === 'P' ? [...new Set([...x.rows.filter(r => r[l.y === 'C' ? 1 : 2]?.[1]).map(r => r[0]), l.k])].sort((p, q) => p - q) : [];
    return h('tr', null, h('td', { class: 'l' }, seg([[1, tt('Alınan')], [-1, tt('Satılan')]], Math.sign(l.q), v => { l.q = Math.abs(l.q) * v; re(); }, tt('Yön'))),
      h('td', null, num(Math.abs(l.q), v => { l.q = Math.max(1, Math.round(Math.abs(v))) * Math.sign(l.q); }, tt('Adet'), 44)),
      h('td', { class: 'l' }, sel(Object.entries(YON).filter(([k]) => k !== 'S' || D.share), l.y, v => { l.y = v; l.k = v === 'C' || v === 'P' ? fit(v, l.e, l.k ?? x.F) : null; reprice(); }, tt('Tür'))),
      h('td', { class: 'l' }, l.y === 'S' ? F.NONE : sel(D.exp.map(q => [q.e, F.date(q.e)]), l.e, v => { l.e = +v; if (l.k != null) l.k = fit(l.y, l.e, l.k); reprice(); }, tt('Vade'))),
      h('td', { class: 'l' }, ks.length ? sel(ks.map(k => [k, kf(k)]), l.k, v => { l.k = +v; reprice(); }, tt('Kullanım fiyatı')) : F.NONE),
      h('td', null, num(F.num(l.p * D.scale, l.y === 'F' || l.y === 'S' ? 2 : pdec), v => { l.p = v / D.scale; }, tt('Giriş fiyatı'), 76)), h('td', null, l.v ? F.pct(l.v * 100, 1) : F.NONE),
      h('td', null, h('button', { class: 'lnk', 'aria-label': tt('Bacağı çıkar'), onclick: () => { st.L.splice(i, 1); re(); } }, '×')));
  }
  function build() {
    const cur = PRE.find(p => p[0] === st.pre);
    clear(right).append(h('h3', null, tt('Kazanç grafiği'), h('span', { class: 'sp0' }), h('button', { onclick: () => { st.L = []; st.pre = ''; st.touched = true; build(); } }, tt('Temizle'))),
      h('div', { class: 'cl' }, h('span', null, tt('Hazır strateji')), sel([['', tt('kendi kurduğun')], ...PRE.map(p => [p[0], p[1]])], st.pre, v => { if (v) { preset(v); build(); } }, tt('Hazır strateji')), cur ? h('span', { class: 'mute' }, cur[2]) : null), legs, res);
    clear(legs).append(st.L.length ? h('table', null, h('thead', null, h('tr', null, [[tt('Yön'), 'l'], [tt('Adet')], [tt('Tür'), 'l'], [tt('Vade'), 'l'], [tt('Kullanım'), 'l'], [tt('Fiyat')], [tt('Oynaklık')], ['']].map(([t, c]) => h('th', { class: c || '', style: { cursor: 'default' } }, t)))), h('tbody', null, st.L.map(legRow))) : h('div', { class: 'er' }, st.pre ? tt('Bu vadede bu stratejiyi kuracak kadar fiyatlı sözleşme yok. Başka bir vade seç.') : tt('Zincirdeki bir fiyata tıkla ya da hazır bir strateji seç.')));
    result();
  }
  function result() {
    clear(res); if (!st.L.length) return;
    const L = st.L, R = solve(D, L), g = greeks(D, L), x = by(D, R.e), cost = L.reduce((s, l) => s + (l.y === 'C' || l.y === 'P' ? l.q * l.p : 0), 0) * D.size, s = (x.atm || .3) * Math.sqrt(R.n / 365), ks = L.filter(l => l.k).map(l => l.k);
    const a = Math.min(x.F * Math.exp(-2.4 * s), ...ks.map(k => k * .98), ...R.be.filter(b => b > D.spot * .5).map(b => b * .98)), b = Math.max(x.F * Math.exp(2.4 * s), ...ks.map(k => k * 1.02), ...R.be.filter(q => q < D.spot * 2).map(q => q * 1.02)), G = [...new Set([...Array.from({ length: 121 }, (_, i) => a + (b - a) * i / 120), ...ks, ...R.be])].filter(v => v >= a && v <= b).sort((p, q) => p - q);
    const dS = value(D, L, D.spot * 1.01, 0) - value(D, L, D.spot, 0), f = 'big', be = R.be.map(v => F.num(v, D.spot > 1000 ? 0 : 2));
    res.append(xy({ title: 'kazanc', h: 270, x: { label: tt`${D.name} fiyatı`, f: D.spot > 1000 ? 'n0' : 'n2' }, y: { label: tt('Kâr ve zarar, TL'), f }, lines: [{ n: tt`${F.date(R.e)} sonunda`, p: G.map(S => [S, value(D, L, S, R.n)]), c: 1, fill: true, smooth: 1 }, { n: tt('Bugün'), p: G.map(S => [S, value(D, L, S, 0)]), c: 4, dash: 1, smooth: 1 }], vrefs: [[D.spot, tt('spot')], ...R.be.map(v => [v, tt('başabaş'), 2])] }, bk));
    const I = [[cost >= 0 ? tt('Ödenen prim') : tt('Alınan prim'), F.num(Math.abs(cost), 0) + ' ' + F.TL, tt('Opsiyonların toplam primi; komisyon ve vergi hariç')], [tt('Başabaş'), be.length ? be.join(tt(' ve ')) : tt('yok'), tt`${F.date(R.e)} sonunda kâr ile zararın değiştiği dayanak fiyatları`],
      [tt('En çok kazanç'), TXT(R.max), R.one ? tt('Vade sonunda') : tt('İlk vade sonunda, kalan opsiyonlar bugünkü oynaklıkla değerlenerek; yaklaşık'), R.max > 0 ? 'up' : 'down'], [tt('En çok kayıp'), TXT(R.min), R.one ? tt('Vade sonunda') : tt('İlk vade sonunda; yaklaşık'), R.min < 0 ? 'down' : 'up'],
      [tt('Kârda bitme olasılığı'), R.prob == null ? F.NONE : F.pct(R.prob * 100, 0), tt('Paraya yakın örtük oynaklıkla, log-normal dağılım varsayılarak. Tahmin değildir')], [tt('Dayanak %1 artarsa'), TXT(dS), tt('Bugünkü değere etkisi'), dS >= 0 ? 'up' : 'down'],
      [tt('Bir gün geçerse'), TXT(g.theta), tt('Zaman değerindeki erime; başka hiçbir şey değişmezse'), g.theta >= 0 ? 'up' : 'down'], [tt('Oynaklık 1 puan artarsa'), TXT(g.vega), tt('Bütün bacaklarda aynı anda'), g.vega >= 0 ? 'up' : 'down']];
    res.append(h('dl', { class: 'kv', style: { '--c': 2 } }, I.map(([k, v, t, c]) => h('div', null, h('dt', { 'data-tip': t }, k), h('dd', { class: c || '' }, v)))));
    const sold = L.some(l => l.q < 0 && l.y !== 'S') || L.some(l => l.y === 'F');
    res.append(h('p', { class: 'bn' }, tt`Bir sözleşme ${F.num(D.size, 0)} birim dayanak. ${sold ? tt('Satılan opsiyon ve vadeli pozisyon teminat ister; tutarını Takasbank belirler, burada yoktur. ') : ''}Primin faizi, komisyon ve vergi hesapta yok.`));
  }
  chain(); build();
  return {};
}
