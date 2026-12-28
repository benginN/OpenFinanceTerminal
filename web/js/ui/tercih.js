// Kişisel ayarların uygulanması ve saklanması. Seçim önce ekranda görünür, sonra sunucuya yazılır; sunucu kabul etmezse eski haline döner.
// Değişen her ayar 'ayar' olayıyla duyurulur: şerit, favoriler, tablolar kendini ondan yeniler.
import { $, css, debounce, h, icon } from '../core/dom.js';
import { act, emit, get, on } from '../core/net.js';
import { toast } from './toast.js';
import { tt } from '../core/dil.js';

// -- renk --
const rgb = h => (h = h.trim(), h.length === 4 ? [1, 2, 3].map(i => parseInt(h[i] + h[i], 16)) : [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)));
const hex = c => '#' + c.map(x => Math.round(Math.max(0, Math.min(255, x))).toString(16).padStart(2, '0')).join('');
const lum = h => { const [r, g, b] = rgb(h).map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
export const contrast = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); };
const mix = (a, b, k) => { const q = rgb(b); return hex(rgb(a).map((x, i) => x + (q[i] - x) * k)); };
const hue = h => { const [r, g, b] = rgb(h), m = Math.max(r, g, b), d = m - Math.min(r, g, b); return d < 24 ? null : 60 * (m === r ? ((g - b) / d + 6) % 6 : m === g ? (b - r) / d + 2 : (r - g) / d + 4); };
const gap = (a, b) => { const x = hue(a), y = hue(b); if (x == null || y == null) return 180; const d = Math.abs(x - y); return Math.min(d, 360 - d); };
const light = v => v.theme === 'acik';
// Vurgu rengi yazıda da kullanılır: temanın bütün zeminlerindeki en düşük kontrast
export const worst = h => Math.min(...['--bg', '--panel', '--raise', '--raise2'].map(z => contrast(h, css(z))));
export const readable = (h, v) => { const to = light(v) ? '#000000' : '#ffffff'; for (let k = 0; k <= 1; k += .04) { const q = mix(h, to, k); if (worst(q) >= 4.6) return q; } return to; };
export const accentHex = v => v.accent?.[0] === '#' ? v.accent : v.accents?.[v.accent]?.[light(v) ? 2 : 1] || '';

export function look(v) {
  const r = document.documentElement, a = accentHex(v);
  if (v.theme === 'klasik') delete r.dataset.theme; else r.dataset.theme = v.theme;
  r.dataset.yon = v.colors; r.style.setProperty('--fs', (v.font || 13) + 'px');
  if (!v.density || v.density === 'normal') delete r.dataset.sik; else r.dataset.sik = v.density;
  for (const k of ['--accent', '--accent-ink', '--sel', '--link']) r.style.removeProperty(k);
  if (!a) return;                                  // temanın kendi rengi: hiçbir değere dokunulmaz
  const set = (k, x) => r.style.setProperty(k, x), link = css('--link');
  set('--accent', a); set('--accent-ink', contrast(a, '#0a0a0a') >= contrast(a, '#ffffff') ? '#0a0a0a' : '#ffffff'); set('--sel', mix(css('--panel'), a, .13));
  // Bağlantı rengi vurguyla aynı tona düşerse ikisi ayırt edilmez: mavi vurguda bağlantılar kehribar olur, turuncuda mavi
  if (gap(a, link) < 30) set('--link', (light(v) ? ['#0b57b5', '#9c4e00'] : ['#6db3ff', '#ffb454']).sort((x, y) => gap(y, a) - gap(x, a))[0]);
}

// -- uygulama --
const DRAWN = ['theme', 'accent', 'colors'];       // grafikler rengi çizerken okur; bunlar değişince yeniden çizilir
export function apply(app, v) {
  const old = app.settings; app.settings = v; look(v);
  if (old && app.ws && DRAWN.some(k => old[k] !== v[k])) {
    const now = app.ws.visible();
    for (const p of app.ws.panels()) { if (!p.doc || p.st.fn === 'AYAR') continue; p.unmount(); if (now.includes(p)) p.draw(); else p.dirty = true; }
  }
  emit('ayar', { v, old });
}
export const differs = (d, k) => JSON.stringify(d.v?.[k]) !== JSON.stringify(d.old?.[k]);

// Dil, ülke ve saat değişince açık ekranların hepsi değişir: sayfa yenilenir
const KOK = ['lang', 'ulke', 'saat'], kokten = (a, b) => KOK.some(k => a[k] !== b[k]);
let seq = 0, busy = 0, line = Promise.resolve();
const send = (name, body) => line = line.catch(() => {}).then(() => act(name, body));          // istekler sırayla gider: art arda iki değişiklik sunucuda yer değiştirmesin
const patched = (old, p) => { const v = { ...old, ...p }; if (p.cols) { v.cols = { ...old.cols, ...p.cols }; for (const k in v.cols) if (!v.cols[k]) delete v.cols[k]; } return v; };
// p: yalnız değişen ayarlar. Dönen söz, sunucunun denetlediği hali taşır; kabul edilmeyen değer hatayla döner ve ekranda geri alınır.
export async function save(app, p) {
  const n = ++seq, old = app.settings; busy++;
  apply(app, patched(old, p));
  try {
    const r = await send('settings', p); if (KOK.some(k => k in p && p[k] !== old[k])) location.reload();
    if (n === seq) apply(app, r.s); else if (r.warn) refresh(app);
    if (r.warn) toast(r.warn, '', { ms: 9000 });
    emit('user', { action: 'ayar' });
    return r;
  } catch (e) { if (n === seq) apply(app, old); throw e; } finally { busy--; }
}
// Sıfırlama, geri alma, dosyadan alma: bütün ayarlar sunucudan geldiği gibi uygulanır
export async function bulk(app, name, body) { ++seq; const was = app.settings, r = await send(name, body); if (kokten(r.s, was)) location.reload(); apply(app, r.s); emit('user', { action: 'ayar' }); return r; }
// Ayar başka pencerede değişti ya da bağlantı koptu geldi
export const refresh = debounce(app => { if (busy) return refresh(app); const n = seq; get('ayar').then(v => { if (kokten(v, app.settings)) location.reload(); if (n === seq && !busy) apply(app, v); }).catch(() => {}); }, 150);
export function install(app) {
  on('user', d => { if (d?.action === 'settings' || d?.action === 'restore') refresh(app); });
  on('link', ({ up, first }) => { if (up && !first) refresh(app); });
  const t = tt('Kişiselleştir: renkler, açılış ekranı, favoriler, kısayollar, düzenler (AYAR)');
  $('#help').before(h('button', { id: 'kis', class: 'ib', 'aria-label': t, 'data-tip': t, onclick: () => app.exec('AYAR') }, icon('M2 5h6.5M12.5 5H14M2 11h1.5M7.5 11H14M10.5 3a2 2 0 1 0 0 4 2 2 0 1 0 0-4M5.5 9a2 2 0 1 0 0 4 2 2 0 1 0 0-4')));
}
