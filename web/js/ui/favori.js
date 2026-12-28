// Favoriler: panel başlığındaki yıldız ve üst çubuğun altındaki şerit. Favori bir komut ile o ekrandaki denetim seçimlerinden oluşur. Hiç favori yokken şerit de yoktur.
import { $, h, clear, icon } from '../core/dom.js';
import { on, tell } from '../core/net.js';
import { menu } from './menu.js';
import { moved, sortable } from './sirala.js';
import { ask } from './soru.js';
import { differs, save } from './tercih.js';
import { hide } from './tip.js';
import { toast } from './toast.js';
import { tt } from '../core/dil.js';

const STAR = 'M8 1.7l1.95 3.95 4.35.63-3.15 3.07.75 4.34L8 11.64l-3.9 2.05.75-4.34L1.7 6.28l4.35-.63z';
const code = f => f.c + '|' + Object.keys(f.p || {}).sort().map(k => k + '=' + f.p[k]).join('&');

export function favorites(app) {
  const nav = h('nav', { id: 'fav', 'aria-label': tt('Favoriler') }), rest = new Map();        // rest: denetimin seçilmemişken aldığı değer; geri çevrilen denetim favoriyi değiştirmiş sayılmaz
  const list = () => app.settings.favs || [], label = f => f.n || app.cmd._say(f.c), fail = e => toast(tell(e), 'bad');
  const put = favs => save(app, { favs }).catch(fail);
  const open = (f, e) => app.exec({ ...app.cmd.parse(f.c), p: { ...f.p } }, { split: e?.metaKey || e?.ctrlKey });

  function of(p) {                                 // paneldeki ekranın favori karşılığı
    const cs = p.doc?.controls || [], q = {}, says = [];
    for (const c of cs) if (!(c.id in p.st.p)) rest.set(p.st.fn + c.id, String(c.value));
    for (const [k, v] of Object.entries(p.st.p)) {
      const c = cs.find(x => x.id === k); if (v == null || v === '' || c && rest.get(p.st.fn + k) === String(c.type === 'check' ? c.value : v)) continue;
      q[k] = String(v); const t = c?.options ? c.options.find(o => o[0] === String(v))?.[1] : c?.type === 'check' ? c.label : c && c.value; if (t) says.push(t);
    }
    const c = app.ws.cmdOf(p);
    return { c, n: says.length ? `${app.cmd._say(c)} ${says.slice(0, 2).join(' ')}`.slice(0, 32) : '', p: q };
  }
  const index = p => { const k = code(of(p)); return list().findIndex(f => code(f) === k); };
  let undo = null;
  const drop = i => {
    const old = list(), f = old[i], back = () => { undo = null; put(old); };
    undo = back; setTimeout(() => { if (undo === back) undo = null; }, 9000);
    put(old.filter((_, j) => j !== i)).then(r => { if (undo !== back) return; if (r) toast(tt`“${label(f)}” favorilerden çıktı. Geri almak için tıkla ya da Ctrl+Z.`, '', { click: () => undo === back && back(), ms: 9000 }); else undo = null; });
  };
  addEventListener('keydown', e => { if (undo && (e.ctrlKey || e.metaKey) && !e.shiftKey && e.key === 'z' && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) { e.preventDefault(); undo(); } });
  const toggle = p => { const i = index(p); if (i < 0) put([...list(), of(p)]); else drop(i); };
  // Panel başlığındaki düğme
  const star = p => {
    if (!p.doc) return null; const is = index(p) >= 0, t = is ? tt('Favorilerden çıkar') : tt('Favorilere ekle');
    return h('button', { class: 'ib yl', 'aria-pressed': String(is), 'aria-label': t, 'data-tip': t, onclick: e => { e.stopPropagation(); hide(); toggle(p); } }, icon(STAR));
  };
  const rename = i => { const f = list()[i], name = v => put(list().map((x, j) => j === i ? { ...x, n: v } : x)); ask({ head: tt('Favorinin adı'), note: app.cmd._say(f.c), label: tt('Ad'), value: label(f), ok: tt('Kaydet'), run: name }); };
  const shift = (i, d) => { const j = i + d; if (j >= 0 && j < list().length) { focus = j; put(moved(list(), i, j)); } };

  let focus = -1;
  function draw() {
    const xs = list(), had = nav.contains(document.activeElement) ? [...nav.querySelectorAll('.fv')].indexOf(document.activeElement) : -1, i = focus >= 0 ? focus : had; focus = -1;
    if (!xs.length) { nav.remove(); delete document.body.dataset.fav; return; }
    clear(nav).append(...xs.map((f, j) => h('button', { class: 'fv', tabindex: j === Math.max(0, i) ? 0 : -1, 'data-tip': f.n ? app.cmd._say(f.c) : null, onclick: e => open(f, e), oncontextmenu: e => { e.preventDefault(); hide(); more(e.currentTarget, j); } }, label(f))),
      h('button', { class: 'ib fd', 'aria-label': tt('Favorileri düzenle'), 'data-tip': tt('Favorileri düzenle: ad ver, sırala, kaldır'), onclick: () => app.exec('AYAR favoriler') }, icon('M3 13l.8-3.2L10.9 2.7l2.4 2.4-7.1 7.1zM9.4 4.2l2.4 2.4')));
    if (!nav.isConnected) { $('#top').after(nav); document.body.dataset.fav = ''; }
    if (i >= 0) nav.querySelectorAll('.fv')[Math.min(i, xs.length - 1)].focus();
  }
  // Sağ tık ek yoldur: aynı işler AYAR ekranındaki listede düğme olarak durur
  const more = (at, i) => menu(at, [{ head: label(list()[i]) }, { label: tt('Aç'), run: () => open(list()[i]) }, { label: tt('Yeni panelde aç'), hint: tt('Ctrl+tık'), run: () => open(list()[i], { ctrlKey: true }) }, { label: tt('Adını değiştir…'), run: () => rename(i) },
    i ? { label: tt('Sola taşı'), hint: 'Shift+←', run: () => shift(i, -1) } : null, i < list().length - 1 ? { label: tt('Sağa taşı'), hint: 'Shift+→', run: () => shift(i, 1) } : null, { label: tt('Favorilerden çıkar'), hint: 'Delete', run: () => drop(i) }]);
  nav.addEventListener('keydown', e => {
    const xs = [...nav.querySelectorAll('.fv')], i = xs.indexOf(e.target); if (i < 0 || e.altKey || e.ctrlKey || e.metaKey) return;
    const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key], j = d ? (i + d + xs.length) % xs.length : e.key === 'Home' ? 0 : e.key === 'End' ? xs.length - 1 : -1;
    if (d && e.shiftKey) { e.preventDefault(); shift(i, d); } else if (j >= 0) { e.preventDefault(); xs[i].tabIndex = -1; xs[j].tabIndex = 0; xs[j].focus(); } else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); drop(i); }
  });
  sortable(nav, '.fv', { row: true, done: (a, b) => put(moved(list(), a, b)) });
  on('ayar', d => { if (differs(d, 'favs')) { draw(); for (const p of app.ws.visible()) p.drawHead(); } });
  draw();
  return { star, toggle, index, label, open };
}
