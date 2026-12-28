// Kayıtlı düzenler, kullanıcının kısayolları ve açılış ekranı. Düzen bir sekmenin panel ağacıdır, kısayol bir ya da birkaç komuttur; ikisi de kendi adındaki sekmede açılır.
import { tell } from '../core/net.js';
import { h, s } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { menu } from './menu.js';
import { ask } from './soru.js';
import { save } from './tercih.js';
import { toast } from './toast.js';
import { DEFAULT } from './ws.js';
import { tt, ttk } from '../core/dil.js';
const DUZ = new RegExp(`^(?:duzen|${F.fold(tt('düzen'))})(?:\\s+(.*))?$`);          // "düzen sabah turu"; öteki dillerde o dilin sözcüğü de olur

const same = (a, b) => F.fold(a || '') === F.fold(b || '');
export const keyName = k => k ? k.replace('alt+', 'Alt+').replace(/[a-z]$/, x => x.toUpperCase()).replace(/^f/, 'F') : '';
// Komutlardan panel ağacı: okuma sırasıyla soldan sağa, yukarıdan aşağı. Üçte ilki büyük kalır.
export function grid(app, cmds) {
  const leaf = c => { const q = app.cmd.parse(c) || {}; return { st: { fn: q.fn || 'DES', s: q.s || '', a: q.a || '', l: 0, p: {} } }; }, box = (k, c) => c.length > 1 ? { k, w: c.map(() => 1), c } : c[0];
  const xs = cmds.map(leaf), n = xs.length, w = n < 5 ? 2 : n < 10 ? 3 : 4, rows = [];
  if (n === 3) return box('h', [xs[0], box('v', xs.slice(1))]);
  for (let i = 0; i < n; i += w) rows.push(box('h', xs.slice(i, i + w)));
  return box('v', rows);
}
export const codes = t => t.st ? [t.st.fn] : t.c.flatMap(codes);
// Düzenin küçük şeması
export function sketch(t, W = 54, H = 32) {
  const out = [], put = (n, x, y, w, hh) => { if (n.st) { out.push(s('rect', { x: x + .5, y: y + .5, width: Math.max(1, w - 1), height: Math.max(1, hh - 1) })); return; } const tot = n.w.reduce((a, c) => a + c, 0); let at = 0; n.c.forEach((c, i) => { const k = n.w[i] / tot; if (n.k === 'v') put(c, x, y + at * hh, w, k * hh); else put(c, x + at * w, y, k * w, hh); at += k; }); };
  put(t, 0, 0, W, H); return s('svg', { class: 'dz', viewBox: `0 0 ${W} ${H}`, width: W, height: H, 'aria-hidden': 'true' }, ...out);
}

export function layouts(app) {
  const list = () => app.settings.layouts || [], keys = () => app.settings.keys || [], fail = e => toast(tell(e), 'bad');
  const find = n => list().find(x => same(x.n, n)) || (m => m.length === 1 ? m[0] : null)(list().filter(x => F.fold(x.n).startsWith(F.fold(n))));
  const open = x => app.ws.put(x.n, x.t), at = n => app.ws.tabs.findIndex(t => t.d && same(t.d, n));          // düzenin açık olduğu sekme
  const start = (k, split) => k.c.length === 1 ? app.exec(k.c[0], { split }) : app.ws.put(k.n || keyName(k.k), grid(app, k.c));
  // Aynı adda düzen varsa üstüne yazılır; pencere bunu düğmesinde söyler
  const store = (i, n) => { const t = app.ws.tree(i), xs = list(), j = xs.findIndex(x => same(x.n, n)); return save(app, { layouts: j < 0 ? [...xs, { n, t }] : xs.map((x, q) => q === j ? { ...x, t } : x) }); };
  const keep = (i = app.ws.cur) => ask({ head: tt('Bu düzeni sakla'), note: tt`“${tt(app.ws.tabs[i].n)}” sekmesindeki paneller, sembolleri ve seçimleriyle birlikte saklanır: ${codes(app.ws.tree(i)).join(' · ')}`, label: tt('Düzenin adı'), value: tt(app.ws.tabs[i].n), name: v => list().some(x => same(x.n, v)) ? tt('Üstüne yaz') : tt('Sakla'), run: n => store(i, n) })
    .then(n => { if (n) { app.ws.tabs[i].d = n; app.ws.rename(i, n); toast(tt`“${n}” saklandı. Açmak için: düzen ${n}`, 'good'); } });
  const update = n => { const i = at(n); if (i >= 0) return store(i, n).then(() => toast(tt`“${n}” açık sekmenin hâliyle güncellendi`, 'good')).catch(fail); };
  // Düzenin açık sekmesi saklanan halinden farklılaşmış mı
  const changed = n => { const i = at(n), x = i >= 0 && find(n); return x && JSON.stringify(app.ws.tree(i)) !== JSON.stringify(app.ws.plain(x.t)); };
  const button = () => h('button', { class: 'dzb', 'aria-haspopup': 'menu', 'data-tip': tt('Kayıtlı düzenler: panel düzenini adla sakla, sonra tek tıkla aç'), onclick: e => {
    const n = app.ws.tab.d;
    menu(e.currentTarget, [{ head: list().length ? tt('Kayıtlı düzenler') : tt('Daha düzen saklamadın') }, ...list().map(x => ({ label: x.n, sub: codes(x.t).join(' · '), on: same(x.n, n), run: () => open(x) })), { sep: 1 },
      n && changed(n) ? { label: tt`“${n}” düzenini bu hâliyle güncelle`, run: () => update(n) } : null, { label: tt('Bu sekmeyi düzen olarak sakla…'), run: () => keep() }, { label: tt('Düzenleri yönet'), run: () => app.exec('AYAR düzenler') }]);
  } }, tt('Düzen'));

  // -- komut satırı: yalnız yazılan komutta geçerlidir, bağlantılar ve ekranların kendi komutları etkilenmez --
  const free = k => k.n && !app.fns.has(F.fold(k.n).toUpperCase());                // ekran kodu her zaman ekranı açar
  const typed = (t, split) => { const f = F.fold(t), k = keys().find(x => free(x) && F.fold(x.n) === f); if (k) return () => start(k, split); const m = f.match(DUZ), x = m?.[1] && find(m[1]); return x ? () => open(x) : null; };
  const suggest = t => {
    const f = F.fold(t), m = f.match(DUZ); if (!f) return [];
    return [...keys().filter(k => free(k) && F.fold(k.n).startsWith(f)).map(k => ({ cmd: k.n, say: k.n, code: k.n, name: k.c.map(c => app.cmd._say(c)).join(' · '), tag: F.fold(k.n) === f ? 'Enter' : tt('kısayolun') })),
      ...list().filter(x => m ? F.fold(x.n).startsWith(m[1] || '') : f.length > 1 && F.fold(x.n).startsWith(f)).map(x => ({ cmd: 'düzen ' + x.n, say: 'düzen ' + x.n, code: tt('düzen'), name: x.n + ': ' + codes(x.t).join(' · '), tag: m && F.fold(x.n) === m[1] ? 'Enter' : tt('düzen') }))].slice(0, 6);
  };
  addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.repeat || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || document.querySelector('dialog[open]')) return;          // yazarken Alt+harf özel karakter yazabilir
    const c = /^[a-z]$/i.test(e.key) ? e.key.toLowerCase() : e.code?.match(/^Key([A-Z])$/)?.[1].toLowerCase(), k = e.altKey ? c && 'alt+' + c : /^F(2|8)$/.test(e.key) && e.key.toLowerCase(), x = k && keys().find(q => q.k === k);
    if (x) { e.preventDefault(); start(x); }
  });
  const renamed = (a, b) => { const i = at(a); if (i >= 0) { app.ws.tabs[i].d = b; app.ws.rename(i, b); } };
  return { open, start, keep, update, changed, renamed, button, typed, suggest };
}
// Yeni açılışta gösterilecek sekmeler. Son bırakılanlar durur; seçilen ekranlar önlerine kendi sekmesiyle eklenir.
export function opening(app, v) {
  const c = app.settings, x = c.start === 'duzen' ? (c.layouts || []).find(q => q.n === c.start_layout) : null, t = x ? { n: x.n, d: x.n, root: x.t } : c.start === 'ekran' && c.start_cmds?.length ? { n: ttk('Açılış'), d: ttk('Açılış'), root: grid(app, c.start_cmds) } : null;
  if (!t) return v;
  const tabs = (Array.isArray(v?.tabs) && v.tabs.length ? v : DEFAULT).tabs.slice(), i = tabs.findIndex(q => q.d === t.d);
  if (i < 0) tabs.unshift(t); else tabs[i] = t;
  return { cur: Math.max(0, i), tabs: JSON.parse(JSON.stringify(tabs)) };
}
