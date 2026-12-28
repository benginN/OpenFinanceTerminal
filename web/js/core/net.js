// Sunucuyla konuşan tek yer. Hatalar okunur iletiye çevrilir; bağlantı kopunca arayüz çalışmaya devam eder.
import { tt } from './dil.js';
export class ApiError extends Error { constructor(m, hint, status) { super(m); this.hint = hint || ''; this.status = status; } }

async function req(url, opt) {
  let r;
  try { r = await fetch(url, opt); } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError(tt('Terminal sunucusuna ulaşılamıyor'), tt('Program kapanmış olabilir. Yeniden başlatınca ekran kendiliğinden bağlanır.'), 0);
  }
  let v = null;
  try { v = await r.json(); } catch { /* boş yanıt */ }
  if (r.status === 401 && !url.endsWith('/giris')) location.reload();      // anahtar yenilenmiş: sunucu giriş sayfasını gösterir
  if (!r.ok) throw new ApiError(v?.error?.msg || tt`Sunucu hatası (${r.status})`, v?.error?.hint, r.status);
  return v;
}
const qs = p => { const u = new URLSearchParams(); for (const k in p || {}) if (p[k] != null) u.set(k, p[k] === true ? '1' : p[k] === false ? '0' : p[k]); const s = u.toString(); return s ? '?' + s : ''; };
export const get = (path, params, signal) => req('/api/' + path + qs(params), { signal });
export const post = (path, body) => req('/api/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-BT': '1' }, body: JSON.stringify(body || {}) });
export const act = (name, body) => post('do/' + name, body);
// Hata iletisi ve önerisi arka arkaya iki cümle: “THYA” bulunamadı. Şunlar olabilir: …
export const tell = e => [e.message, e.hint].filter(Boolean).join(/[.!?…:]$/.test(e.message) ? ' ' : '. ');

// Olay akışı
const subs = new Map();
export function on(ev, f) { if (!subs.has(ev)) subs.set(ev, new Set()); subs.get(ev).add(f); return () => subs.get(ev).delete(f); }
export function emit(ev, d) { for (const f of subs.get(ev) || []) try { f(d); } catch (e) { console.error(e); } }
// Sunucunun arkada yürüttüğü iş bitti: anahtar → [an, yeni veri var mı]. Haber, ekranın yanıtından önce gelirse panel buradan anlar.
export const came = new Map();
on('fresh', d => { if (!d.key) return; came.delete(d.key); came.set(d.key, [performance.now(), d.new]); if (came.size > 200) came.delete(came.keys().next().value); });
let es = null, up = null, ver = '', keeper = false, nap;
const EVENTS = ['quotes', 'eod', 'kap', 'snap', 'job', 'health', 'fresh', 'alert', 'user', 'fin', 'toast'], read = e => { try { return JSON.parse(e.data) || {}; } catch { return {}; } };
// Tarayıcı bir adrese en çok altı bağlantı açar; her sekme bir akış tutsaydı yedinci sekme donardı.
// Gizli sekme akışı bırakır, görününce yeniden bağlanıp tazelenir. Alarm bildirimi için sekmelerden biri hep bağlı kalır.
export function connect() {
  if (up === null) navigator.locks?.request('bt-olay', () => { keeper = true; if (!es) connect(); return new Promise(() => {}); });
  clearTimeout(nap); es?.close(); es = null;
  if (document.hidden && !keeper) { up = 'uyku'; return; }
  const me = es = new EventSource('/api/events');
  me.addEventListener('hello', e => {
    const v = read(e).web; if (ver && v && v !== ver) emit('yeni', {}); ver = v || ver;
    if (up !== true) { const first = up === null; up = true; emit('link', { up, first }); }
  });
  for (const n of EVENTS) me.addEventListener(n, e => emit(n, read(e)));
  me.onerror = () => { if (es !== me) return; if (up !== false) { up = false; emit('link', { up }); } if (me.readyState === 2) setTimeout(() => { if (es === me) connect(); }, 3000); };
}
document.addEventListener('visibilitychange', () => {
  clearTimeout(nap); if (up === null) return;
  if (!document.hidden) { if (!es) connect(); } else if (!keeper) nap = setTimeout(() => { es?.close(); es = null; up = 'uyku'; }, 20000);
});
