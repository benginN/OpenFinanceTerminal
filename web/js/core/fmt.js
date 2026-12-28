// Sayı ve tarih biçimleri, seçili dile göre (bt/dil/diller.json): 1.234,56 · %12,3 · 24.12.2026 ya da 1,234.56 · 12.3% · 24 Dec 2026. Boş değer "–" olur.
import { bicim, kod, tt } from './dil.js';
export const NONE = '–';
const B = bicim || { binlik: '.', ondalik: ',', yuzde: '%{}', tarih: '{dd}.{mm}.{y}', gun: '{d} {ay} {y}', puan: 'puan', birim: [[1e12, 'tn'], [1e9, 'mr'], [1e6, 'mn'], [1e3, 'bin']],
  ay: ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'], aylar: ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'] };
export const ondalik = B.ondalik, TL = B.para || 'TL';
const nf = {}, AY = B.ay, YUZ = B.yuzde.split('{}');
const N = d => nf[d] || (nf[d] = (f => ({ format: v => f.format(v).replace(/[,.]/g, c => c === ',' ? B.binlik : B.ondalik) }))(new Intl.NumberFormat('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })));
const p2 = n => String(n).padStart(2, '0');
const ok = v => typeof v === 'number' && isFinite(v);
const yaz = (k, y, m, d, ay) => k.replace(/\{(\w+)\}/g, (_, a) => ({ d, m, y, ay, dd: p2(d), mm: p2(m) })[a]);

// Yuvarlama bt/core/tr.py ile aynı: yarım yukarı. Yuvarlanınca sıfır olan sayı işaret almaz.
const zero = s => !/[1-9]/.test(s);
const signed = (v, d, sign, w) => { if (!ok(v)) return NONE; const s = N(d).format(Math.abs(v)); return (zero(s) ? '' : v < 0 ? '−' : sign ? '+' : '') + (w ? w[0] + s + w[1] : s); };
export const num = (v, d = 2) => signed(v, d, false);
export const sgn = (v, d = 2) => signed(v, d, true);
export const pct = (v, d = 2, sign = false) => signed(v, d, sign, YUZ);
// Fiyatın basamağı büyüklüğüne göre: kur 4, hisse 2, binlik endeks 2, küçük kripto 6
export const pdec = v => { const a = Math.abs(v); return a >= 1 || a === 0 ? 2 : a >= 0.1 ? 4 : a >= 0.001 ? 5 : 8; };
// 0,83 TL'lik hisse 0,8300 yazılmaz: kuruşa tam oturan fiyat iki basamakla gösterilir
export const px = (v, dec) => ok(v) ? num(v, dec ?? (Math.abs(v) < 1 && Math.abs(v) >= 0.01 && Math.abs(v * 100 - Math.round(v * 100)) < 1e-7 ? 2 : pdec(v))) : NONE;
const UNITS = B.birim, BIT = B.bitisik || kod === 'en' ? '' : ' ';
export function big(v, d) {
  if (!ok(v)) return NONE;
  const a = Math.abs(v);
  for (const [k, u] of UNITS)
    if (a >= k * 0.9995) return num(v / k, d ?? (a / k >= 100 ? 0 : a / k >= 10 ? 1 : 2)) + BIT + u;
  return num(v, d ?? (a >= 100 || Number.isInteger(v) ? 0 : 2));
}
// Adımı tam gösteren en az basamak: 2,5 için 1, 0,25 için 2
const digits = q => { let d = 0; while (d < 8 && Math.abs(q * 10 ** d - Math.round(q * 10 ** d)) > 1e-6 * 10 ** d * q) d++; return d; };
// Eksen etiketi. top: eksendeki en büyük değer; bir milyona dek açık yazılır (10.250), üstünde bütün etiketler aynı birimle (0,5 mn, 1,0 mn)
export function axis(v, f, step, top) {
  if (f === 'date') return date(v);
  const d = step ? digits(step) : 0;
  if (f === 'pct' || f === 'pc') return pct(v, Math.min(d, 2));
  const a = Math.max(Math.abs(v), top || 0), u = v && a >= 1e6 && UNITS.find(([k]) => a >= k);
  if (u) return num(v / u[0], step ? digits(step / u[0]) : 0) + BIT + u[1];
  return num(v, d) + (f === 'x' ? 'x' : '');
}
export const ymd = v => { v = typeof v === 'string' && v.includes('-') ? +v.slice(0, 10).replaceAll('-', '') : +v; return [Math.floor(v / 10000), Math.floor(v / 100) % 100, v % 100]; };
export function date(v) { if (!v) return NONE; const [y, m, d] = ymd(v); return d ? yaz(B.tarih, y, m, d, AY[m - 1]) : m ? ayyil(m, y) : String(y); }
const ayyil = (m, y) => yaz(B.ayyil || '{ay} {y}', y, m, 0, AY[m - 1] || '?');
// Hesap tablosuna giden tarih
export const duz = v => { if (!v) return NONE; if (kod === 'tr') return date(v); let [y, m, d] = ymd(+v > 9999999 ? v : +v * 100); return m ? `${y}-${p2(m)}` + (d ? '-' + p2(d) : '') : String(y); };
export const dayLong = v => { const [y, m, d] = ymd(v); return yaz(B.gun, y, m, d, B.aylar[m - 1]); };
export const short = v => { const [y, m, d] = ymd(v); return yaz(B.aykisa || '{d} {ay}', y, m, d, AY[m - 1]); };
export const ym = v => { v = +v; if (!v) return NONE; if (v > 9999999) v = Math.floor(v / 100); return ayyil(v % 100, Math.floor(v / 100)); };
export const month3 = m => AY[m - 1];
// Yazılan saat: sunucunun verdiği çizelge (bt/core/saat.py), gelene kadar İstanbul. yer: hangi şehrin saati olduğu
let saat = { yer: 'İstanbul', g: [[0, 10800]] };
export const saatKur = z => { if (z?.g?.length) saat = z; };
export const yer = () => saat.yer;
export const fark = t => { const g = saat.g; let i = g.length - 1; while (i > 0 && g[i][0] > t) i--; return g[i][1]; };
const tz = t => new Date((t + fark(t)) * 1000);
export const time = t => { if (!t) return NONE; const d = tz(t); return `${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}`; };
export const today = () => { const d = tz(Date.now() / 1000); return d.getUTCFullYear() * 10000 + (d.getUTCMonth() + 1) * 100 + d.getUTCDate(); };
export const tday = t => { const d = tz(t); return d.getUTCFullYear() * 10000 + (d.getUTCMonth() + 1) * 100 + d.getUTCDate(); };
export const dg = t => t ? short(tday(t)) + (Math.floor(tday(t) / 1e4) !== Math.floor(today() / 1e4) ? ' ' + Math.floor(tday(t) / 1e4) : '') : NONE;
export const dt = t => t ? (tday(t) === today() ? '' : dg(t) + ' ') + time(t) : NONE;
export const ago = t => { const s = Date.now() / 1000 - t; return s < 60 ? tt('az önce') : s < 3600 ? tt`${Math.floor(s / 60)} dk önce` : s < 86400 ? tt`${Math.floor(s / 3600)} sa önce` : tt`${Math.floor(s / 86400)} gün önce`; };

export const bitis = s => String(s).replace(/−(?=[%\d])/g, '−\u2060');          // satır sonunda eksi işareti sayısından ayrılmasın
// Tek kapı: bloklardaki biçim kodunu metne çevirir.
export function f(v, k = 'str', dec) {
  if (v == null || v === '') return NONE;
  if (typeof v === 'object') return NONE;
  switch (k) {
    case 'str': case 'sym': return bitis(v);
    case 'px': return px(v, dec);
    case 'pct': return pct(v, dec ?? 2, true);
    case 'pc': return pct(v, dec ?? 1);
    case 'chg': return sgn(v, dec ?? 2);
    case 'int': case 'n0': return num(v, 0);
    case 'n1': return num(v, 1); case 'n2': return num(v, dec ?? 2); case 'n3': return num(v, 3); case 'n4': return num(v, 4);
    case 'n24': return num(v, 4).replace(/00$/, '');          // hisse başına tutar: 2,7536 ama 30,00
    case 'big': return big(v, dec);
    case 'x': return ok(v) ? num(v, dec ?? (Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 10 ? 1 : 2)) + 'x' : NONE;
    case 'bp': return ok(v) ? sgn(v, 0) + ' bp' : NONE;
    case 'pp': return ok(v) ? sgn(v, dec ?? 2) + ' ' + B.puan : NONE;
    case 'date': return date(v); case 'dt': return dt(v); case 'dg': return dg(v); case 'time': return time(v); case 'ym': return ym(v); case 'y': return String(Math.floor(v / 1e4));
    case 'days': return ok(v) ? tt`${num(v, 0)} gün` : NONE;
    case 'yn': return v ? tt('Evet') : tt('Hayır');
    default: return String(v);
  }
}
export const SIGNED = new Set(['pct', 'chg', 'bp', 'pp']);
export const NUMERIC = new Set(['px', 'pct', 'pc', 'chg', 'int', 'n0', 'n1', 'n2', 'n3', 'n4', 'n24', 'big', 'x', 'bp', 'pp', 'date', 'dt', 'dg', 'time', 'ym', 'y', 'days', 'spark', 'bar']);
export const DATES = new Set(['date', 'dt', 'dg', 'time', 'ym']);
export const tone = (v, k, dec) => SIGNED.has(k) && ok(v) && !zero(N(k === 'bp' ? 0 : dec ?? 2).format(Math.abs(v))) ? (v > 0 ? 'up' : 'down') : '';
// Elle yazılan sayı; bt/core/tr.py num_in ile aynı kural. "1.234,5" ve "1,234.5" ikisi de 1234,5'tir; tek ayraçlı "1.234" seçili dilin ondalığına göre okunur
export function parse(t) {
  t = String(t ?? '').trim().replace(/[%₺$€\s]/g, '').replace('−', '-');
  if (!t) return null;
  const v = t.lastIndexOf(','), n = t.lastIndexOf('.'), kume = /^-?[1-9]\d{0,2}([.,]\d{3})+$/.test(t);
  if (v >= 0 && n >= 0) t = v > n ? t.replaceAll('.', '').replace(',', '.') : t.replaceAll(',', '');
  else if (v >= 0) t = kume && B.ondalik === '.' ? t.replaceAll(',', '') : t.replace(',', '.');
  else if (n >= 0 && kume && B.ondalik !== '.') t = t.replaceAll('.', '');
  const x = Number(t);
  return isFinite(x) ? x : null;
}
// Sunucuya giden sayı: sunucu tek ayraçlı "7.125"i binlik sayar, bu yüzden noktalı ondalık kullanan dillerde virgülle gönderilir. Sayı olmayan yazı olduğu gibi kalır
export const yolla = t => { t = String(t ?? '').trim(); const x = B.ondalik === '.' && /^[-−%₺$€\s]*[\d.,]*\d[\d.,]*[%₺$€\s]*$/.test(t) ? parse(t) : null; return x === null ? t : String(x).replace('.', ','); };
// Kutuya konan ya da kopyalanan düz sayı: binliksiz, seçili dilin ondalığıyla
export const plain = v => String(v).replace('.', B.ondalik);
const FOLD = { ı: 'i', İ: 'i', ş: 's', Ş: 's', ğ: 'g', Ğ: 'g', ü: 'u', Ü: 'u', ö: 'o', Ö: 'o', ç: 'c', Ç: 'c', â: 'a', î: 'i', û: 'u' };
export const fold = t => String(t ?? '').replace(/[ıİşŞğĞüÜöÖçÇâîû]/g, c => FOLD[c]).toLowerCase();
export const upper = t => String(t ?? '').toLocaleUpperCase('tr-TR');
export const cmp = (a, b) => a == null ? (b == null ? 0 : 1) : b == null ? -1 : typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b), kod);
