// Arayüz dili. Metinler Türkçe yazılır: tt('Kaydet') ya da tt`${n} hisse`. /dil.js modüllerden önce yüklenir ve seçili dilin sözlüğünü bırakır; olmayan metin olduğu gibi kalır.
// Sunucudan gelen ekranlar çevrilmiş gelir (bt/dil), burada yalnız tarayıcı kodunun kendi yazıları vardır.
const D = globalThis.BT_DIL || { kod: 'tr', b: null, m: {} };
export const kod = D.kod, bicim = D.b, diller = D.diller || [], rtl = D.b?.yon === 'rtl';
export const ttk = s => s;          // saklanan ad: Türkçesi saklanır, gösterilirken tt()'den geçer; böylece dil değişince o da değişir
// Komutun yazı parçası seçili dilde gösterilir: MOST ALMANYA → MOST GERMANY; program Türkçesini saklar (bt/dil/komut.py yaz ile aynı kural)
const KE = D.k || {}, KR = Object.keys(KE).length ? new RegExp(`(?<![\\p{L}\\p{N}_])(?:${Object.keys(KE).sort((a, b) => b.length - a.length).map(x => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})(?![\\p{L}\\p{N}_])`, 'gu') : null;
export const ke = a => KR && a ? a.replace(KR, m => KE[m]) : a;
const cogul = { tek: () => 0, fr: n => n < 2 ? 0 : 1, '': n => n === 1 ? 0 : 1,
  ru: n => n !== Math.trunc(n) ? 1 : n % 10 === 1 && n % 100 !== 11 ? 0 : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? 1 : 2,
  pl: n => n !== Math.trunc(n) ? 1 : n === 1 ? 0 : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? 1 : 2,
  ar: n => n === 0 ? 0 : n === 1 ? 1 : n === 2 ? 2 : n % 100 >= 3 && n % 100 <= 10 ? 3 : n % 100 >= 11 ? 4 : 5 }[D.b?.cogul || ''] || (() => 0);
const say = v => typeof v === 'number' ? v : Number((String(v).match(/\d[\d.,\s]*/)?.[0] || '2').replace(/[^\d]/g, ''));
export function tt(s, ...v) {
  if (typeof s === 'string') return D.m[s] ?? s;
  const q = s.reduce((a, x, i) => a + `{${i - 1}}` + x);                                   // tt`…` : kalıbın adı "{0} hisse"
  return (D.m[q] ?? q).replace(/\{(\d+)((?:\|[^{}|]*)+)?\}/g, (_, i, b) => b ? (b = b.slice(1).split('|'), b[Math.min(cogul(say(v[i])), b.length - 1)]) : String(v[i] ?? ''));
}
