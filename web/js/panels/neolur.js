// Faiz, kur, petrol, altın ya da borsa oynarsa ne olur. Ölçümler sunucudan yıl yıl çapraz toplamlarla gelir; kaydırınca hesap burada yapılır.
// data: bt/fn/riskler.py neolur(). İlk bölüm bt/model/etken.py'nin aynısıdır; tests/test_etken.py ikisini karşılaştırır.
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { link } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

// --- hesap (tarayıcı gerektirmez) ---------------------------------------------------------------------------
const yer = (i, j, k) => i > j ? yer(j, i, k) : i * k - i * (i - 1) / 2 + j - i;
function ters(a) {
  const n = a.length, m = a.map((r, i) => [...r, ...a.map((_, j) => +(i === j))]);
  for (let c = 0; c < n; c++) {
    let p = c; for (let r = c + 1; r < n; r++) if (Math.abs(m[r][c]) > Math.abs(m[p][c])) p = r;
    if (Math.abs(m[p][c]) < 1e-11) return null;
    [m[c], m[p]] = [m[p], m[c]]; const d = m[c][c]; for (let j = c; j < 2 * n; j++) m[c][j] /= d;
    for (let r = 0; r < n; r++) if (r !== c && m[r][c]) { const f = m[r][c]; for (let j = c; j < 2 * n; j++) m[r][j] -= f * m[c][j]; }
  }
  return m.map(r => r.slice(n));
}
function coz(z, y, ix, x, k) {
  const m = [0, ...ix.map(i => i + 1)], M = m.length, n = z[0], c = m.map(i => Math.sqrt(z[yer(i, i, k)]));
  if (n < M + 11 || c.some(v => !v)) return null;
  const q = ters(m.map((i, a) => m.map((j, b) => z[yer(i, j, k)] / (c[a] * c[b])))); if (!q) return null;
  const v = m.map((i, a) => y[i] / c[a]), X = [0, ...x.map((w, a) => w / c[a + 1])], b = q.map(r => r.reduce((s, w, j) => s + w * v[j], 0));
  let rss = Math.max(0, y.at(-1) - b.reduce((s, w, i) => s + w * v[i], 0)); if (rss < 1e-9 * y.at(-1)) rss = 0;
  return [b.reduce((s, w, i) => s + w * X[i], 0), rss / (n - M) * X.reduce((s, a, i) => s + a * q[i].reduce((t, w, j) => t + w * X[j], 0), 0)];
}
const T90 = [3.078, 1.886, 1.638, 1.533, 1.476, 1.44, 1.415, 1.397, 1.383, 1.372, 1.363, 1.356, 1.35, 1.345];
const t80 = g => { const n = Math.max(1, g - 1); return n <= T90.length ? T90[n - 1] : 1.2816 + .89 / n; };
function dl(q) {
  if (q.length < 2) return 0;
  const w = q.map(x => 1 / x[1]), S = w.reduce((a, b) => a + b, 0), m = q.reduce((a, x, i) => a + x[0] * w[i], 0) / S, c = S - w.reduce((a, b) => a + b * b, 0) / S;
  return c > 0 ? Math.max(0, (q.reduce((a, x, i) => a + w[i] * (x[0] - m) ** 2, 0) - (q.length - 1)) / c) : 0;
}
const topla = a => a[0].map((_, i) => a.reduce((s, r) => s + r[i], 0));
export const log100 = p => 100 * Math.log(Math.max(1e-6, 1 + p / 100)), ustel = v => (Math.exp(Math.min(v, 500) / 100) - 1) * 100;
// A'nın, oynatılan etkenlere (S: ad → logaritmik % ya da puan) regresyonundan etkisi. son: yalnız son bu kadar yıl
export function etki(D, A, S, son = 0) {
  const ks = Object.keys(S).filter(k => k in D.no); if (!ks.length) return { v: 0, h: 0, yil: 0, ayni: 0, p: A.p };
  const ix = ks.map(k => D.no[k]), x = ks.map(k => S[k]), k = D.es.length + 1, ys = Object.keys(A.y).sort().slice(-son), z = y => A.x?.[y] || D.z[y];
  const t = coz(topla(ys.map(z)), topla(ys.map(y => A.y[y])), ix, x, k); if (!t) return null;
  const q = ys.map(y => coz(z(y), A.y[y], ix, x, k)).filter(c => c && c[1] > 0), t2 = t[1] > 0 ? dl(q) : 0;
  return { v: t[0], h: t80(q.length) * Math.sqrt(t[1] + t2), yil: q.length, ayni: q.filter(c => c[0] * t[0] > 0).length, p: A.p };
}
export function etkenOlcu(D, k) {
  const i = D.no[k] + 1, n = D.es.length + 1;
  return { y: Object.fromEntries(Object.entries(D.z).map(([y, z]) => [y, [...Array.from({ length: n }, (_, j) => z[yer(i, j, n)]), z[yer(i, i, n)]]])), p: D.es[i - 1].p };
}
export const hareket = (D, S) => Object.fromEntries(D.es.map(e => [e.k, e.k in S ? { v: S[e.k], h: 0, yil: 0, ayni: 0, p: e.p, sabit: 1 } : etki(D, etkenOlcu(D, e.k), S) || { v: 0, h: 0, yil: 0, ayni: 0, p: e.p }]));
export function kur(data) {
  for (const e of data.es) e.k = e.id;
  const D = { ...data, no: Object.fromEntries(data.es.map((e, i) => [e.k, i])) }, sek = Object.fromEntries(data.sek.map(x => [x[1], x[2]]));
  D.varlik = s => { const e = data.es.find(e => e.sym === s); return e ? etkenOlcu(D, e.k) : sek[s] || data.ana[s]; };
  return D;
}
// Ölçüm (A.y) ya da vekil (A.ana: beta × taban varlık + ek duyarlıklar)
export function sonuc(D, A, S, m, bel = {}) {
  if (!A) return null;
  if (!A.ana) return etki(D, A, S);
  const a = bel[A.ana] ||= etki(D, D.varlik(A.ana), S); if (!a) return null;
  let v = A.b * a.v, s = (A.v[''] || 0) * a.v ** 2;
  for (const k in A.g) if (m[k]) v += A.g[k] * m[k].v;
  for (const k in A.v) if (k && m[k]) s += A.v[k] * m[k].v ** 2;
  return { v, h: Math.sqrt((A.b * a.h) ** 2 + 1.2816 ** 2 * s), yil: 0, ayni: 0 };
}
export const belirsiz = e => Math.abs(e.v) < .8416 / 1.2816 * e.h;
export const yuzde = e => (e.p ? [e.v, e.v - e.h, e.v + e.h] : [ustel(e.v), ustel(e.v - e.h), ustel(e.v + e.h)]);
// Kuponu bugünkü faize eşit, altı ayda bir ödeyen on yıllık tahvilin faizi dy puan oynayınca fiyatı % kaç değişir
export function tahvil(y, dy, n = 20) {
  const r = Math.max(-1, y + dy) / 200; let p = 100 / (1 + r) ** n; for (let i = 1; i <= n; i++) p += y / 2 / (1 + r) ** i;
  return p - 100;
}
const orta = a => a.filter(v => v != null).length < 3 ? null : ortanca(a);          // iki dönemin ortası bir şey söylemez
export const ortanca = a => { a = a.filter(v => v != null).sort((x, y) => x - y); const n = a.length; return n ? n % 2 ? a[n >> 1] : (a[n / 2 - 1] + a[n / 2]) / 2 : null; };

// Benzer dönemler: asıl etken yarım yılda en az bu kadar oynamış, öteki oynatılanlar da aynı yöne gitmiş. Hiç yoksa aynı yöndeki en sert beşi (az: 1)
export function benzer(D, U) {
  const ks = Object.keys(U).filter(k => U[k] && D.olay[k]); if (!ks.length) return null;
  const buyuk = k => Math.abs(D.es[D.no[k]].p ? U[k] : log100(U[k])) / (D.sd[k] || 1), k = ks.sort((a, b) => buyuk(b) - buyuk(a))[0], y = U[k] > 0 ? '+' : '-';
  const o = D.olay[k][y].map((x, i) => ({ a: x[0], b: x[1], v: x[2], r: x[3], i })).filter(x => ks.every(j => j === k || (x.r[D.no[j]] ?? 0) * U[j] > 0));
  const q = o.filter(x => Math.abs(x.v) >= Math.abs(U[k]) - 1e-9);
  return { k, y, az: q.length < 3 ? 1 : 0, bulunan: q.length, d: (q.length < 3 ? o.slice(0, 5) : q).sort((a, b) => b.a - a.a), ol: D.olay[k].ol, bas: D.olay[k].bas };
}

// --- ekran --------------------------------------------------------------------------------------------------
const oku = t => { t = String(t).replace(/[^\d.,−-]/g, '').replace('−', '-'); return parseFloat(F.ondalik === ',' ? t.replace(/\./g, '').replace(',', '.') : t.replace(/,/g, '')); };
const yon = v => v > 0 ? 'up' : v < 0 ? 'down' : '';

export function mount(el, data, bk) {
  const D = kur(data), st = bk.state || (bk.states.neolur ||= {}), E = Object.fromEntries(data.es.map(e => [e.k, e])), ix = E.borsa;
  if (!st.s || st.u !== data.u) Object.assign(st, { u: data.u, s: { ...data.hazir[0].s }, y: false });          // açılışta ilk hazır senaryo uygulanır
  for (const k in st.s) if (!E[k]) delete st.s[k];
  const yeni = (e, v) => e.p ? e.now + v : e.now * (1 + v / 100), bas = e => e.p || Math.abs(e.uc) <= 20 ? 1 : 0;
  const dg = (e, v, i = true) => e.p ? tt`${i ? F.sgn(v, Math.abs(v) % 1 ? 2 : 0) : F.num(Math.abs(v), v % 1 ? 2 : 0)} puan` : F.pct(i ? v : Math.abs(v), v % 1 ? 1 : 0, i);
  const soz = (e, v) => e.p ? (v > 0 ? tt`${e.ad} ${F.num(v, v % 1 ? 2 : 0)} puan artarsa` : tt`${e.ad} ${F.num(-v, v % 1 ? 2 : 0)} puan düşerse`)
    : v > 0 ? tt`${e.ad} ${F.pct(v, v % 1 ? 1 : 0)} yükselirse` : tt`${e.ad} ${F.pct(-v, v % 1 ? 1 : 0)} düşerse`;
  const yz = (v, d = 1) => F.pct(v, d, true);
  // kaydırıcı: faizde doğrudan puan; ötekilerde yukarı ve aşağı aynı oranla açılır (−%50 ile +%100 eşit uzaklıktadır)
  const konum = (e, v) => e.p ? v : 100 * Math.log(1 + v / 100) / Math.log(1 + e.uc / 100), deger = (e, t) => { if (e.p) return t; const v = ((1 + e.uc / 100) ** (t / 100) - 1) * 100; return Math.round(v / e.adim) * e.adim; };

  // --- kaydırıcılar ---
  const satir = {};
  const kutu = h('div', { class: 'nl-ks' }, data.es.map(e => {
    const git = v => { st.s[e.k] = v; ciz(); };
    const r = h('input', { type: 'range', min: e.p ? -e.uc : -100, max: e.p ? e.uc : 100, step: e.p ? e.adim : 'any', 'aria-label': e.ad, oninput: x => git(deger(e, +x.target.value)),
      onkeydown: x => { const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[x.key]; if (d && !e.p) { x.preventDefault(); const lim = e.uc, v = (st.s[e.k] ?? 0) + d * e.adim; git(Math.max(-100 * lim / (100 + lim), Math.min(lim, v))); } } });
    const n = h('input', { class: 'in', inputmode: 'decimal', 'aria-label': tt`${e.ad}, yeni düzey`, onfocus: x => x.target.select(), onchange: x => { const v = oku(x.target.value); if (isFinite(v) && (e.p || v > 0)) git(e.p ? Math.max(-50, Math.min(100, +(v - e.now).toFixed(3))) : Math.max(-95, Math.min(900, +((v / e.now - 1) * 100).toFixed(2)))); else ciz(); } });
    const t = h('span', { class: 'nl-t' }), x = h('button', { class: 'nl-x', 'aria-label': tt`${e.ad}: serbest bırak`, 'data-tip': tt('Serbest bırak: ötekilerle birlikte kendiliğinden oynar'), onclick: () => { delete st.s[e.k]; ciz(); } }, '×');
    const kok = h('div', { class: 'nl-k' }, h('span', { class: 'nl-a' }, link(bk, `${e.sym} GP`, e.ad)), h('span', { class: 'nl-n' }, h('span', { class: 'mute' }, F.num(e.now, e.dec) + ' →'), n), r, t, x);
    satir[e.k] = { kok, r, n, t, x, e };
    return kok;
  }));
  const hazir = h('div', { class: 'seg nl-h' }, data.hazir.map(p => h('button', { onclick: () => { st.s = { ...p.s }; ciz(); } }, p.ad)));
  const kip = h('div', { class: 'seg' }, [[false, tt('kendiliğinden oynar'), tt('Dokunmadığın etkenler geçmişte bu harekete nasıl eşlik ettiyse öyle oynar')], [true, tt('yerinde durur'), tt('Dokunmadığın etkenler hiç oynamaz: yalnız senin oynattığının etkisi kalır')]].map(([v, a, i]) => h('button', { 'data-tip': i, onclick: () => { st.y = v; ciz(); } }, a)));
  const hukum = h('div', { class: 'nl-s', 'aria-live': 'polite' }), govde = h('div');

  // --- tablo parçaları ---
  const cubuk = (e, [a, b]) => { const [v, lo, hi] = yuzde(e), p = x => Math.max(0, Math.min(100, (x - a) / (b - a) * 100)); return h('div', { class: 'nl-b', 'aria-hidden': 'true' }, h('i', { class: 'z', style: { left: p(0) + '%' } }), h('i', { class: 'r', style: { left: p(lo) + '%', width: Math.max(.5, p(hi) - p(lo)) + '%' } }), h('b', { class: yon(v), style: { left: p(v) + '%' } })); };
  const aralik = e => { const [, lo, hi] = yuzde(e), y = e.p ? x => F.sgn(x, 2) : yz; return e.h ? tt`${y(lo)} ile ${y(hi)}` : ''; };
  const soluk = e => belirsiz(e) && e.h > 0;
  function etkiSatiri(x, dom, yas) {
    const e = x.e, p = soluk(e), [v] = yuzde(e);
    return h('tr', { class: (x.ben ? 'b ' : '') + (p ? 'nl-p' : '') }, h('td', { class: 'l' }, x.cmd ? link(bk, x.cmd, x.ad) : x.ad, x.alt ? h('small', { class: 'mute' }, ' ' + x.alt) : null),
      h('td', { class: p ? '' : yon(v) }, e.p ? tt`${F.sgn(v, 2)} puan` : yz(v)), h('td', { class: 'nm mute' }, aralik(e)), h('td', { class: 'nl-c' }, cubuk(e, dom)),
      h('td', { class: 'nm mute', 'data-tip': x.tip || (e.yil ? tt`${e.yil} yılın her biri ayrı ölçüldü; ${e.ayni} tanesinde yön buydu` : null) }, x.not || (p && e.yil >= 5 && e.ayni >= .8 * e.yil ? tt`${e.ayni}/${e.yil} yıl aynı yönde, ama aralık geniş` : p ? tt('geçmiş ayırt edemiyor') : e.yil ? tt`${e.ayni}/${e.yil} yıl aynı yönde` : '')),
      yas ? h('td', { class: 'nm' + (x.y == null ? ' mute' : '') }, x.y == null ? '–' : e.p ? F.sgn(x.y, 2) : yz(x.y)) : null);
  }

  function ciz() {
    const U = st.s, S = {}; if (st.y) for (const e of data.es) S[e.k] = 0;
    for (const k in U) S[k] = E[k].p ? U[k] : log100(U[k]);
    const m = hareket(D, S), bel = {}, hes = A => sonuc(D, A, S, m, bel), acik = Object.keys(U), tek = acik.length === 1 ? E[acik[0]] : null, dur = k => k in U || st.y;
    // kaydırıcıların görünüşü
    for (const k in satir) {
      const { kok, r, n, t, x, e } = satir[k], el_ = k in U, v = el_ ? U[k] : st.y ? 0 : yuzde(m[k])[0], [, lo, hi] = yuzde(m[k]);
      kok.classList.toggle('on', el_); r.value = konum(e, v); n.value = F.num(yeni(e, v), e.dec); x.style.visibility = el_ ? '' : 'hidden';
      t.textContent = el_ ? (U[k] ? dg(e, U[k]) : tt('yerinde')) : st.y ? tt('yerinde') : !acik.length ? '' : e.p ? tt`kendiliğinden ${F.sgn(v, 2)}` : tt`kendiliğinden ${yz(v)}`;
      t.title = !el_ && !st.y && acik.length ? tt`Geçmişte bu harekete böyle eşlik etti. Olası aralık: ${e.p ? F.sgn(lo, 2) : yz(lo)} ile ${e.p ? F.sgn(hi, 2) : yz(hi)}` : '';
    }
    const es = o => o && Object.keys(o).length === acik.length && acik.every(k => o[k] === U[k]);
    [...hazir.children].forEach((b, i) => b.setAttribute('aria-pressed', String(!!es(data.hazir[i].s))));
    [...kip.children].forEach((b, i) => b.setAttribute('aria-pressed', String(!!st.y === !!i)));
    clear(hukum); clear(govde);
    if (!acik.some(k => U[k])) { hukum.append(h('p', null, tt('Yukarıdan bir senaryo seç ya da bir kaydırıcıyı oynat.'))); return; }

    // --- satırlar ---
    const Y = benzer(D, U), yas = (vals, i) => Y && orta(Y.d.map(d => d.r[i])), ys = [];
    const ben = data.ben && { ...data.ben, e: hes(data.ben.t) };
    if (ben?.e && ben.k) {          // portföyün etkisi kalemlerinin toplamıdır; aralığı bütününün kendi geçmişinden gelir
      ben.k = ben.k.map(([ad, w, A]) => ({ ad, w, A, e: hes(A) })); const t = ben.k.reduce((a, x) => a + (x.e ? x.w * yuzde(x.e)[0] : 0), 0);
      ben.e = { ...ben.e, v: log100(t) };
    }
    const benY = Y && ben?.o?.[Y.k] ? orta(Y.d.map(d => ben.o[Y.k][Y.y][d.i])) : null, ad = data.ben && { ornek: tt('Bu örnek portföy'), portfoy: tt('Portföyün'), liste: tt('Bu liste') }[data.ben.tur] || data.ben?.ad;
    if (ben?.e && !(data.ben.tur === 'sembol' && data.es.some(e => dur(e.k) && e.sym === data.ben.sym))) ys.push({ ad, e: ben.e, ben: 1, y: benY, alt: data.ben.ccy && data.ben.tur !== 'sembol' ? tt`${data.ben.ccy} olarak` : '' });
    for (const k of ['borsa', 'sp']) if (E[k] && !dur(k)) ys.push({ ad: E[k].ad, cmd: `${E[k].sym} DES`, e: m[k], y: yas(0, D.no[k]) });
    if (E.faiz && m.faiz.v) {
      const f = m.faiz, b = [f.v, f.v + f.h, f.v - f.h].map(d => tahvil(E.faiz.now, d)), L = b.map(log100);
      ys.push({ ad: tt('10 yıllık tahvil'), cmd: `${E.faiz.sym} DES`, e: { v: L[0], h: (L[2] - L[1]) / 2, yil: f.yil, ayni: f.ayni }, not: f.h ? null : tt('hesap, ölçüm değil'), tip: tt`${data.tahvil}: faizi bugünkü piyasa faizi olan, altı ayda bir kupon ödeyen on yıllık tahvilin yeni faizle fiyatı` });
    }
    for (const [a, s, A] of data.ek) if (A) ys.push({ ad: a, cmd: `${s} DES`, e: hes(A) });
    for (const k of ['altin', 'kur', 'petrol']) if (E[k] && !dur(k)) ys.push({ ad: E[k].ad, cmd: `${E[k].sym} DES`, e: m[k], y: yas(0, D.no[k]) });
    const ns = data.es.length, sek = data.sek.map(([a, s, A], i) => ({ ad: a, A, cmd: data.bist ? `SEKT ${s.split(':')[1]}` : s ? `${s} DES` : null, e: hes(A), y: s ? yas(0, data.vs.indexOf(a, ns)) : null })).filter(x => x.e).sort((a, b) => a.e.v - b.e.v);
    const his = data.his.map(([s, a, k, A]) => ({ s, a, k, e: hes(A) })).filter(x => x.e).sort((a, b) => a.e.v - b.e.v);

    // --- hüküm ---
    const ana = ys[0]?.ben || ys[0]?.cmd?.startsWith(ix.sym) ? ys[0] : null, kes = sek.filter(x => !soluk(x.e)), kotu = kes[0], iyi = kes.at(-1), p = (...a) => a.filter(Boolean).join(' ');
    const bir = x => { const [v, lo, hi] = yuzde(x.e); return soluk(x.e) ? tt`${x.ad} için geçmiş yön göstermiyor: olası aralık ${yz(lo)} ile ${yz(hi)}.` : tt`${x.ad} yaklaşık ${yz(v)} değişir; olası aralık ${yz(lo)} ile ${yz(hi)}.`; };
    const cum = [ana && bir(ana)];
    if (ana?.ben && !dur('borsa')) cum.push(bir(ys[1]));
    if (sek.length) cum.push(!kes.length ? tt('Sektörlerin hiçbirinde geçmiş yönü ayırt edemiyor.') : kotu.e.v < 0 && iyi.e.v > 0 ? tt`En çok zarar gören sektör ${kotu.ad} (${yz(yuzde(kotu.e)[0])}), en çok kazanan ${iyi.ad} (${yz(yuzde(iyi.e)[0])}).` : kotu.e.v < 0 ? tt`En çok zarar gören sektör ${kotu.ad} (${yz(yuzde(kotu.e)[0])}).` : tt`En çok kazanan sektör ${iyi.ad} (${yz(yuzde(iyi.e)[0])}).`);
    if ('faiz' in U && U.faiz) { const v = tahvil(E.faiz.now, U.faiz); cum.push(v < 0 ? tt`${data.tahvil} ${F.pct(-v, 1)} değer kaybeder.` : tt`${data.tahvil} ${F.pct(v, 1)} değer kazanır.`); }
    const pre = data.hazir.find(x => es(x.s));
    hukum.append(h('h4', null, (tek ? soz(tek, U[tek.k]) : pre?.ad || tt`Bu ${acik.length} etken birlikte oynarsa`) + ':'), h('p', null, F.bitis(p(...cum))));
    // Son yıllarda ilişki yön değiştirdiyse bütün yılların ölçümü tek başına yanıltır
    if (tek && !st.y && !dur('borsa')) {
      const q = etki(D, etkenOlcu(D, 'borsa'), S, 5), w = m.borsa;
      if (q && w.yil >= 10 && q.v * w.v < 0 && Math.abs(q.v) >= 1) hukum.append(h('p', { class: 'nl-u' }, F.bitis(q.v < 0 ? tt`Dikkat: ${data.bas} yılından beri ${ix.ad} böyle günlerde çoğunlukla yükseldi, ama son beş yılda ilişki ters döndü (${yz(ustel(q.v))}).` : tt`Dikkat: ${data.bas} yılından beri ${ix.ad} böyle günlerde çoğunlukla düştü, ama son beş yılda ilişki ters döndü (${yz(ustel(q.v))}).`)));
    }

    // --- ne olur tablosu ---
    const hep = [...ys, ...sek], tum = hep.flatMap(x => yuzde(x.e)), sinir = Math.max(...hep.map(x => Math.abs(yuzde(x.e)[0]))) * 2.2, dom = [Math.max(Math.min(0, ...tum), -sinir), Math.min(Math.max(0, ...tum), sinir)];
    if (dom[1] - dom[0] < 1) { dom[0] -= .5; dom[1] += .5; }
    const bw = h('tr', null, h('th', { class: 'l' }, ''), h('th', null, tt('Etki')), h('th', { class: 'nm', 'data-tip': tt('Geçmişte dört yılın üçünde etki bu aralıkta kaldı. Aralık yalnız senin oynattığın etkenin etkisi içindir; başka haberlerin getireceği oynaklık bunun dışındadır') }, tt('Olası aralık')), h('th', { class: 'nl-c' }), h('th', { class: 'nm' }, tt('Ne kadar güvenilir')), Y ? h('th', { class: 'nm', 'data-tip': tt('Aşağıdaki benzer dönemlerde gerçekten yaşanan değişimin ortancası; üçten az dönemin kaydı varsa boş') }, tt('Yaşanan')) : null);
    const kisa = sek.length > 13 && !st.hepsi, gor = kisa ? [...sek.slice(0, 5), ...sek.slice(-3)] : sek;
    govde.append(h('section', { class: 'bk' }, h('h3', null, tt('Ne olur')), h('div', { class: 'tb' }, h('table', { class: 'nl-tb' }, h('thead', null, bw), h('tbody', null, ys.map(x => etkiSatiri(x, dom, Y)), sek.length ? h('tr', { class: 'g' }, h('td', { colspan: Y ? 6 : 5 }, data.bist ? tt('Sektörler') : data.u === 'US' ? tt('Sektörler (ABD sektör fonları)') : tt('Sektörler (büyük şirketlerin son bir yılı)'))) : null, gor.map(x => etkiSatiri(x, dom, Y))))),
      sek.length > 13 ? h('button', { class: 'lnk', onclick: () => { st.hepsi = !st.hepsi; ciz(); } }, kisa ? tt`En alttaki 5 ve en üstteki 3 sektör yazılı; ${sek.length} sektörün hepsini göster` : tt('Sektörleri kısalt')) : null));

    // --- portföyün kalemleri ---
    if (ben?.k?.length > 1) {
      const k = ben.k.filter(x => x.e).map(x => ({ ...x, y: yuzde(x.e)[0] })).map(x => ({ ...x, kt: x.w * x.y })).sort((a, b) => a.kt - b.kt), d2 = [Math.min(0, ...k.map(x => yuzde(x.e)[1])), Math.max(0, ...k.map(x => yuzde(x.e)[2]))];
      govde.append(h('section', { class: 'bk' }, h('h3', null, tt('Kalem kalem')), h('div', { class: 'tb' }, h('table', { class: 'nl-tb' }, h('thead', null, h('tr', null, h('th', { class: 'l' }, tt('Kod')), h('th', { class: 'nm' }, tt('Ağırlık')), h('th', null, tt('Etki')), h('th', { class: 'nm' }, tt('Olası aralık')), h('th', { class: 'nl-c' }), h('th', null, tt('Katkı')))),
        h('tbody', null, k.map(x => h('tr', { class: soluk(x.e) ? 'nl-p' : '' }, h('td', { class: 'l' }, x.ad), h('td', { class: 'nm' }, F.pct(x.w * 100, 1)), h('td', { class: soluk(x.e) ? '' : yon(x.y) }, yz(x.y)), h('td', { class: 'nm mute' }, aralik(x.e)), h('td', { class: 'nl-c' }, cubuk(x.e, d2)), h('td', null, F.sgn(x.kt, 2)))))))));
    }

    // --- hisseler ---
    if (his.length > 20) {
      const [a, b] = [his.slice(0, 10), his.slice(-10).reverse()], d3 = [Math.min(0, ...[...a, ...b].map(x => yuzde(x.e)[1])), Math.max(0, ...[...a, ...b].map(x => yuzde(x.e)[2]))];
      const liste = (t, xs) => h('div', { style: { 'min-width': 0 } }, h('section', { class: 'bk' }, h('h3', null, t), h('div', { class: 'tb' }, h('table', { class: 'nl-tb' }, h('tbody', null, xs.map(x => { const q = soluk(x.e), v = yuzde(x.e)[0]; return h('tr', { class: q ? 'nl-p' : '' }, h('td', { class: 'l', 'data-tip': x.a }, link(bk, `${x.s} DES`, x.s.split(':')[1])), h('td', { class: 'l nm nl-ad' }, x.a), h('td', { class: 'l nm mute nl-ad' }, x.k), h('td', { class: q ? '' : yon(v) }, yz(v)), h('td', { class: 'nl-c' }, cubuk(x.e, d3))); }))))));
      govde.append(h('div', { class: 'rw', style: { '--gc': 'minmax(0,1fr) minmax(0,1fr)' } }, liste(a[4].e.v < 0 ? tt('En çok zarar gören 10 hisse') : tt('En az kazanan 10 hisse'), a), liste(b[4].e.v > 0 ? tt('En çok kazanan 10 hisse') : tt('En az zarar gören 10 hisse'), b)));
      govde.append(h('p', { class: 'bn nl-n0' }, data.bist ? tt`BIST'in en büyük ${data.n} hissesi. Soluk satırda geçmiş yönü ayırt edemiyor.` : tt`${data.ad}: en büyük ${data.n} hisse. Bir yıllık fiyatı olan hissenin duyarlığı, sektörününkinden ya da endeksinkinden beta ile bulunur; kendi son yılı buna eklenir. Soluk satırda geçmiş yönü ayırt edemiyor.`));
    }
    if (Y) govde.append(donemler(Y, U, m, ben, ad, sek, kes));
    govde.append(h('section', { class: 'bk' }, h('h3', null, tt('Nasıl ölçüldü')),
      h('p', { class: 'bn' }, tt`${data.bas} yılından bu yana ${data.hf} haftanın değişimlerinden. Her yıl ayrı da ölçüldü: aralık, ilişkinin yıldan yıla ne kadar değiştiğini de içerir ve geçmişte dört yılın üçünde tuttu. Soluk satırda etki, aralığına göre küçüktür: yönün doğru çıkma olasılığı beşte dördün altındadır.`),
      h('p', { class: 'bn' }, tt('Bu bir tahmin değil, geçmişteki ortalama tepkidir. Faiz neden oynadıysa sonuç ona göre değişir: büyüme hızlandığı için artan faiz ile enflasyon korkusundan artan faiz hisseye aynı şeyi yapmaz. O yüzden yukarıdaki gerçek dönemlere de bak.')),
      h('p', { class: 'bn' }, data.ben?.tur === 'sembol' ? link(bk, data.ben.cmd, tt`${data.ben.ad} eski krizlerde ne yaptı`) : data.ben ? link(bk, data.ben.cmd, data.ben.tur === 'liste' ? tt('Bu liste eski krizlerde ne yaptı') : tt('Bu portföy eski krizlerde ne yapardı')) : link(bk, 'ISL', tt('Kendi portföyünü gir')), data.wirp ? [' · ', link(bk, 'WIRP', tt('Piyasa merkez bankasından ne bekliyor'))] : null, ' · ', link(bk, 'GC', tt('Faiz eğrisi')))));
  }

  // --- benzer dönemler ---
  function donemler(Y, U, m, ben, ad, sek, kes) {
    const e = E[Y.k], v = U[Y.k], yil = Math.floor(Y.bas / 1e4), n = Y.d.length, buy = e.p ? F.num(Math.abs(v), v % 1 ? 2 : 0) : F.pct(Math.abs(v), v % 1 ? 1 : 0);
    // Dönemlerdeki hareket kaydırıcıdakinden büyüktür; karşılaştırma aynı büyüklükte olsun diye ölçüm dönemlerin ortanca hareketi için yapılır
    const med = ortanca(Y.d.map(d => d.v)), S = {}; if (st.y) for (const x of data.es) S[x.k] = 0;
    for (const k in U) S[k] = E[k].p ? U[k] : log100(U[k]); S[Y.k] = e.p ? med : log100(med);
    const M = hareket(D, S), bel = {}, bek = A => { const x = A && sonuc(D, A, S, M, bel); return x && yuzde(x)[0]; }, kol = [];
    if (ben?.o?.[Y.k]) kol.push({ ad, r: d => ben.o[Y.k][Y.y][d.i], ol: ben.o[Y.k].ol, m: ben.k ? yuzde({ v: log100(ben.k.reduce((a, x) => a + (x.A ? x.w * (bek(x.A) ?? 0) : 0), 0)), h: 0 })[0] : bek(ben.t), ben: 1 });
    const et = k => E[k] && k !== Y.k && kol.push({ ad: E[k].ad, r: d => d.r[D.no[k]], ol: Y.ol[D.no[k]], m: yuzde(M[k])[0], p: E[k].p, k });
    et('borsa'); et('sp');
    const ns = data.es.length, iki = kes.length > 1 ? [kes[0], kes.at(-1)] : sek.length > 1 ? [sek[0], sek.at(-1)] : [];
    for (const x of iki) { const i = data.vs.indexOf(x.ad, ns); if (i >= 0) kol.push({ ad: x.ad, r: d => d.r[i], ol: Y.ol[i], m: bek(x.A) }); }
    et('altin'); et('kur'); et('petrol'); et('faiz');
    const G = (k, x) => x == null ? h('td', { class: 'mute' }, '–') : h('td', { class: yon(x) }, k.p ? F.sgn(x, 2) : yz(x)), K = kol.map(k => ({ ...k, med: orta(Y.d.map(k.r)) }));
    const bas = Y.az ? (Y.bulunan ? tt`${yil} yılından beri yarım yılda bu kadar sert bir hareket yalnız ${Y.bulunan} kez görüldü; aşağıda aynı yöndeki en sert ${n} dönem var.` : tt`${yil} yılından beri yarım yılda bu kadar sert bir hareket hiç görülmedi; aşağıda aynı yöndeki en sert ${n} dönem var.`)
      : e.p ? (v > 0 ? tt`${yil} yılından beri ${e.ad} yarım yılda en az ${buy} puan ${n} kez arttı.` : tt`${yil} yılından beri ${e.ad} yarım yılda en az ${buy} puan ${n} kez düştü.`) : v > 0 ? tt`${yil} yılından beri ${e.ad} yarım yılda en az ${buy} ${n} kez yükseldi.` : tt`${yil} yılından beri ${e.ad} yarım yılda en az ${buy} ${n} kez düştü.`;
    const say = k => Y.d.filter(d => k.r(d) != null).length, a = K.find(k => (k.ben || k.k === 'borsa') && say(k) >= 3), var_ = a ? say(a) : 0, art = a && Y.d.filter(d => a.r(d) > 0).length;
    const son = var_ < 3 ? '' : var_ === n ? tt`${a.ad} bunların ${art} tanesinde yükseldi; ortancası ${yz(a.med)}, olağan bir yarım yılda ${yz(a.ol)}.` : tt`${a.ad} için ${var_} dönemin kaydı var: ${art} tanesinde yükseldi; ortancası ${yz(a.med)}, olağan bir yarım yılda ${yz(a.ol)}.`;
    // Yaşanan, olağan yarım yılla farkıdır: borsa zaten çoğu dönemde yükselir
    const fark = var_ >= 3 && a.ol != null && a.m != null ? a.med - a.ol : null, bu = e.p ? tt`${F.sgn(med, 1)} puan` : yz(med);
    const uy = fark == null || Math.abs(fark) < .5 && Math.abs(a.m) < .5 ? '' : fark * a.m < 0 ? tt`Ölçüm ile yaşanan uyuşmuyor: ortanca hareket (${bu}) için ölçüm ${yz(a.m)} der, yaşananın olağandan farkı ${yz(fark)}. İkisi de yazılı; tek birine güvenme.`
      : Math.abs(fark) < .4 * Math.abs(a.m) || Math.abs(fark) > 2.5 * Math.abs(a.m) ? tt`Ölçüm ile yaşanan aynı yönde ama büyüklükleri tutmuyor: ortanca hareket (${bu}) için ölçüm ${yz(a.m)} der, yaşananın olağandan farkı ${yz(fark)}.` : tt`Ölçüm ile yaşanan uyuşuyor: ortanca hareket (${bu}) için ölçüm ${yz(a.m)} der, yaşananın olağandan farkı ${yz(fark)}.`;
    const ust = (t, x0, f, tip) => h('tr', { class: 'b' }, h('td', { class: 'l', 'data-tip': tip }, t), h('td', null, x0 == null ? '' : e.p ? F.sgn(x0, 2) : yz(x0)), K.map(k => G(k, f(k))));
    return h('section', { class: 'bk' }, h('h3', null, tt('Geçmişte benzer dönemler')), h('p', { class: 'nl-d' }, F.bitis([bas, son, uy].filter(Boolean).join(' '))),
      h('div', { class: 'tb wide' }, h('table', null, h('thead', null, h('tr', null, h('th', { class: 'l' }, tt('Yarım yıl')), h('th', null, e.ad), K.map(k => h('th', null, k.ad)))),
        h('tbody', null, Y.d.map(d => h('tr', null, h('td', { class: 'l' }, tt`${F.ym(d.a)} – ${F.ym(d.b)}`), h('td', null, e.p ? F.sgn(d.v, 2) : yz(d.v)), K.map(k => G(k, k.r(d))))),
          ust(tt('Ortanca'), med, k => k.med, tt('Bu dönemlerin yarısı bundan iyi, yarısı kötü')), ust(tt('Olağan yarım yıl'), Y.ol[D.no[Y.k]], k => k.ol, tt('Aynı geçmişteki bütün yarım yılların ortancası')), ust(tt('Ölçüme göre'), med, k => k.m, tt('Bu dönemlerin ortanca hareketi için ölçülen etki; olağan gidişin üstüne eklenir'))))),
      h('p', { class: 'bn' }, tt('Dönemler üst üste binmez. Faizde puan, ötekilerde yüzde değişim; temettü dahil değildir. Boş hücre: o yıllarda geçmişi yok.'), data.iner ? ' ' + tt('2012 öncesinin fiyatları arkada iniyor; gelince dönemler kendiliğinden çoğalır.') : ''));
  }

  el.append(hukum, h('div', { class: 'cl' }, hazir), kutu, h('div', { class: 'cl nl-m' }, h('span', null, tt('Dokunmadığın etkenler:')), kip), govde);
  ciz();
  return {};
}
