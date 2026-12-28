// Saat dilimi: tarayıcının dilimi ve o dilimin saat değişiklikleri sunucuya bildirilir (bt/core/saat.py). Sunucu metne yazdığı saatleri, fmt.js sayıları aynı çizelgeyle yazar.
import { act } from './net.js';

export const dilim = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch { return ''; } };
export const dilimler = () => { try { return Intl.supportedValuesOf('timeZone'); } catch { return []; } };

const DAY = 86400;
// O dilimin UTC farkı, saniye
function fark(ad) {
  const f = new Intl.DateTimeFormat('en-US', { timeZone: ad, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' });
  return t => { const p = {}; for (const x of f.formatToParts(t * 1000)) p[x.type] = +x.value; return Math.round((Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000 - t) / 60) * 60; };
}
// [[andan başlayarak, fark]…]: 2015'ten üç yıl sonrasına. On günde bir bakılır, değiştiği aralıkta an ikiye bölerek bulunur
export function cizelge(ad) {
  const f = fark(ad), a = Date.UTC(2015, 0, 1) / 1000, son = Math.floor(Date.now() / 1000 / DAY) * DAY + 3 * 365 * DAY, out = [[0, f(a)]];
  for (let t = a; t < son; t += 10 * DAY) {
    if (f(t + 10 * DAY) === out.at(-1)[1]) continue;
    let x = t, y = t + 10 * DAY; const eski = out.at(-1)[1];
    while (y - x > 60) { const m = Math.floor((x + y) / 120) * 60; if (f(m) === eski) x = m; else y = m; }
    out.push([y, f(y)]);
  }
  return out;
}
export const bildir = ad => act('saat', { ad, g: cizelge(ad) });
// Sunucu bu tarayıcının dilimini bilmiyorsa ya da çizelgesi bitmek üzereyse bildirir. Dönen: bir şey değişti mi
export async function tani(v) {
  const s = v.saat && v.saat !== 'borsa' ? v.saat : dilim(), z = v.zone || {};
  if (!s || z.dilim === s && Date.now() / 1000 < z.son + 700 * DAY) return false;
  try { await bildir(s); return true; } catch { return false; }
}
