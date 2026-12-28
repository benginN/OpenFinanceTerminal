// Zaman grafiğinde ölçme: iki gün arasında ne değişti, ne kadar sürdü. Grafiklerin sürükleyerek ölçmesi, dönem yüzdesi ve kaydedilen resim aynı kuralı buradan alır.
import { h } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { tt } from '../core/dil.js';

const DAY = 864e5, fin = v => typeof v === 'number' && isFinite(v);
export const t2n = v => { const [y, m, d] = F.ymd(v); return Date.UTC(y, m - 1, d || 1) / DAY; };
export const n2t = n => { const d = new Date(n * DAY); return d.getUTCFullYear() * 10000 + (d.getUTCMonth() + 1) * 100 + d.getUTCDate(); };
export function lower(a, v) { let l = 0, r = a.length; while (l < r) { const m = l + r >> 1; if (a[m] < v) l = m + 1; else r = m; } return l; }

// Görünen aralık düğmeleri takvim ayıyla sayılır: "1 yıl" getiri tablosundakiyle aynı günden başlar (bt/model/market.py period_starts). Ekranlar aralığı günle verir.
const AY = new Map([[31, 1], [92, 3], [183, 6], [365, 12], [366, 12], [1095, 36], [1096, 36], [1826, 60], [1827, 60]]);
export function geri(n, gun) {
  const m = AY.get(gun); if (!m) return n - gun;
  const d = new Date(n * DAY), y = d.getUTCFullYear(), k = d.getUTCMonth() - m, son = new Date(Date.UTC(y, k + 1, 0)).getUTCDate();
  return Date.UTC(y, k, Math.min(d.getUTCDate(), son)) / DAY;
}

// Ölçünün türü. Fiyat, endeks ve tutarda yüzde; faiz, oran ve makasta fark; sütunlarda toplam ya da ortalama. Ekran kendi türünü olc ile söyleyebilir (ui.py line).
const ORAN = new Set(['pct', 'pc', 'pp', 'bp', 'x', 'chg']), BP = /\bbp\b|baz puan|basis point/i;
export const bicim = (b, q) => q.f && q.f !== 'm' ? q.f : b.f || 'n2';
export function tur(b, q, eq) {
  if (eq) return 'yuzde';
  if (q.olc || b.olc) return q.olc || b.olc;
  const f = bicim(b, q), t = b.title || '';
  if (q.kind === 'hist') return ORAN.has(f) || /%/.test(t) ? 'ort' : 'toplam';
  if (f === 'pct' || f === 'pc' || f === 'pp') return 'puan';
  if (ORAN.has(f) || BP.test(t)) return 'fark';
  if (/^n[1-4]/.test(f) && !b.base && !b.log) return /%/.test(t) ? 'puan' : 'fark';
  if (f === 'n0' && b.zero) return 'fark';
  // Aynı birimdeki serilerden biri sıfırın altına iniyorsa hepsi farkla ölçülür: yan yana biri yüzde, öteki tutar yazmasın
  return b.series.some(x => x.kind !== 'hist' && bicim(b, x) === f && x.v.some(v => fin(v) && v <= 0)) ? 'fark' : 'yuzde';
}
export const yuzde = v => F.pct(v, Math.abs(v) >= 1000 ? 0 : 2, true);
// i ile j arası (i < j) ne değişti: {v, t metin, c ton}. Sütunda iki uç da sayılır.
export function degisim(b, q, i, j, k) {
  const f = bicim(b, q), a = q.v[i], z = q.v[j], bp = f === 'bp' || BP.test(b.title || '');
  if (k === 'toplam' || k === 'ort') {
    const xs = q.v.slice(i, j + 1).filter(fin); if (!xs.length) return null;
    const v = xs.reduce((p, x) => p + x, 0) / (k === 'ort' ? xs.length : 1), t = F.f(v, f, b.dec);
    return { v, t: k === 'ort' ? tt`ortalama ${t}` : tt`toplam ${t}`, c: '' };
  }
  if (!fin(a) || !fin(z)) return null;
  if (k === 'yuzde') { if (!(a > 0)) return null; const v = (z / a - 1) * 100; return { v, t: yuzde(v), c: F.tone(v, 'pct') }; }
  const v = z - a;
  return { v, t: k === 'puan' ? F.f(v, 'pp') : bp ? (v && Math.abs(v) < 1 ? F.sgn(v, 3) + ' bp' : F.f(v, 'bp')) : f === 'x' ? F.sgn(v, Math.abs(v) >= 10 ? 1 : 2) + 'x' : f === 'big' ? (v > 0 ? '+' : '') + F.big(v) : f === 'px' || f === 'chg' ? F.sgn(v, b.dec ?? F.pdec(z)) : F.sgn(v, +f.slice(1) || 0), c: '' };
}

// Arada geçen süre. Her seansın noktası olan yerde seans sayılır; seyreltilmiş eski yıllarda, haftalık ve aylık seride takvim konuşur. tam: bu günden sonrası eksiksiz (ui.py line).
// a, z: etikette yazan iki gün
export function sure(q, i, j, tam, a = q.x[i], z = q.x[j]) {
  const x = q.x, n = Math.round(z - a), g = [];
  for (let k = Math.max(1, i - 8); k <= Math.min(x.length - 1, j + 8); k++) g.push(x[k] - x[k - 1]);
  g.sort((a, b) => a - b);
  const orta = g[g.length >> 1] || 1, say = tam ? x[i] >= t2n(tam) : x.length < 690;
  if (orta <= 1 && say && n <= 400) {
    let hs = false; for (let k = Math.max(0, i - 8); k <= Math.min(x.length - 1, j + 8) && !hs; k++) hs = [2, 3].includes(((x[k] % 7) + 7) % 7);          // 1 Ocak 1970 perşembe: 2 cumartesi, 3 pazar
    return hs ? tt`${j - i} gün` : tt`${j - i} seans`;
  }
  const A = new Date(a * DAY), Z = new Date(z * DAY), ay = (Z.getUTCFullYear() - A.getUTCFullYear()) * 12 + Z.getUTCMonth() - A.getUTCMonth() - (orta < 25 && Z.getUTCDate() < A.getUTCDate() ? 1 : 0);
  if (ay >= 24) return ay % 12 ? tt`${F.num(ay / 12, 1)} yıl` : tt`${ay / 12} yıl`;
  if (orta >= 25 || ay >= 4) return tt`${Math.max(1, ay)} ay`;
  return orta >= 6 && n % 7 === 0 ? tt`${n / 7} hafta` : tt`${n} gün`;
}
// Bir yıldan uzun aralıkta yıllık karşılığı: üç yılda %78, yılda %21
export const yillik = (v, gun) => gun >= 540 && v > -100 ? ((1 + v / 100) ** (365.25 / gun) - 1) * 100 : null;

// "14 Tem → 31 Tem"; yıl, aralık son noktanın yılında değilse ya da yıl atlıyorsa yazar
export function aralik(a, z, xf, son) {
  if (xf === 'y') return `${Math.floor(a / 1e4)} → ${Math.floor(z / 1e4)}`;
  if (xf === 'ym') return `${F.ym(a)} → ${F.ym(z)}`;
  const y = v => Math.floor(v / 1e4), yil = y(a) !== y(z) || y(z) !== y(son), g = v => F.short(v) + (yil ? ' ' + y(v) : '');
  return `${g(a)} → ${g(z)}`;
}

// Sürükleyerek ölçüldüğünü ipucu söyler; kullanıcı bir kez ölçünce susar
let bildi = null;
export const acemi = () => { try { return !(bildi ??= localStorage.getItem('bt.olc')); } catch { return false; } };
export const ogrendi = () => { if (!bildi) try { localStorage.setItem('bt.olc', bildi = '1'); } catch { bildi = '1'; } };
// Görünen aralığın değişimi, grafiğin başlığında: "1 yıl +%26,24 · S&P 500 +%7,20". Resim aynı bilgiyi (dn) büyük yazar.
export const yazdonem = (q, ipucu) => Object.assign(h('span', { class: 'gdn', 'data-tip': ipucu || null }, h('span', null, q.ad), ' ', h('b', { class: q.c || null }, q.t), q.n ? h('span', null, ` · ${q.n} `, h('b', { class: q.kc || null }, q.k)) : null), { dn: q });
