// Tabloda sütun seçimi: gizle, sırala, varsayılana dön. Seçim "ekran | tablonun adı" ile ayarlarda durur. Sonradan eklenen yeni sütun hep görünür ve ekranın
// kendi sırasındaki yerine girer. İlk sütun satırın adıdır, gizlenmez ve yerinden oynamaz.
import { h, clear, icon } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { on } from '../core/net.js';
import { menu } from './menu.js';
import { moved, sortable } from './sirala.js';
import { differs, save } from './tercih.js';
import { hide } from './tip.js';
import { toast } from './toast.js';
import { tt } from '../core/dil.js';

const AY = /(^|\s)(ocak|subat|mart|nisan|mayis|haziran|temmuz|agustos|eylul|ekim|kasim|aralik|oca|sub|mar|nis|may|haz|tem|agu|eyl|eki|kas|ara)(?=\s|$)/g;
// Başlıktaki sembol, sektör, sayı ve tarih atılır: "THYAO: geçmiş dönemler" ile "GARAN: geçmiş dönemler" aynı tablodur
export function key(b, d) {
  let t = F.fold(b.id || b.title || '');
  if (!b.id) {
    for (const x of [d?.sym?.name, d?.sym?.code, d?.sym?.sector, d?.sub]) if (x && String(x).length > 1) t = t.replaceAll(F.fold(x), ' # ');
    t = (' ' + t.replace(/[\d.,:;()%+\-–−·|/“”"'?!]+/g, ' ')).replace(AY, ' ').replace(AY, ' ').replace(/\s+/g, ' ').trim();
  }
  return `${d?.fn || ''}|${t}`.slice(0, 150);
}
// Doğal sıra + kullanıcının seçimi → görünen sütunlar. all: seçilebilenler, kullanıcının sırasıyla
export function choose(cols, c) {
  const fixed = cols.slice(0, 1), tail = cols.slice(1).filter(x => !x.label), free = cols.slice(1).filter(x => x.label);
  let all = free;
  if (c?.o?.length) {
    const at = new Map(c.o.map((id, i) => [id, i])); all = free.filter(x => at.has(x.id)).sort((a, b) => at.get(a.id) - at.get(b.id));
    free.forEach((x, i) => { if (!at.has(x.id)) all.splice(i ? all.indexOf(free[i - 1]) + 1 : 0, 0, x); });
  }
  const off = new Set(c?.h || []), shown = all.filter(x => !off.has(x.id));
  return { all, off, cols: [...fixed, ...shown, ...tail], hidden: all.length - shown.length };
}

// Çizilmiş tablolar: seçim başka yerden de değişebilir (aynı tablo ikinci panelde, AYAR ekranında sıfırlama). Bağ zayıftır; ekrandan kalkan tablo bellekte tutulmaz.
const drawn = new WeakMap(); let armed = false;
const arm = app => { if (armed) return; armed = true; on('ayar', d => { if (differs(d, 'cols')) for (const p of app.ws.panels()) for (const el of p.body.querySelectorAll('.bk')) { const t = drawn.get(el); if (t && t.now() !== t.was) el.replaceWith(t.again()); } }); };

let win = null;
export const shut = back => { if (!win) return; const w = win; win = null; w.box.remove(); if (back) document.querySelector(`[data-st="${CSS.escape(w.k)}"]`)?.focus(); };
addEventListener('pointerdown', e => { if (win && !win.box.contains(e.target)) shut(); }, true);

// Tablonun başlığına giden parçalar. again(): tabloyu yeniden kurar; seçim değişince eldeki satırlarla çizilir, sunucuya gidilmez
export function picker(b, bk, again) {
  const base = b.cols.filter(c => !c.hide), app = bk.app;
  if (b.csv === false || base.length < 4 || !app?.settings?.cols || !bk.panel?.doc) return { cols: base, hidden: 0, base };
  arm(app);
  const k = key(b, bk.panel.doc), now = () => JSON.stringify(app.settings.cols[k]), was = now(), q = choose(base, app.settings.cols[k]);
  const button = h('button', { class: 'stb', 'data-st': k, 'aria-haspopup': 'dialog', 'aria-label': q.hidden ? tt`Sütunlar, ${q.hidden} gizli` : tt('Sütunlar'), 'data-tip': tt('Sütunları göster, gizle, sırala'), onclick: e => { hide(); if (win?.k === k) shut(true); else panel(e.currentTarget, b, base, k, app); } }, icon('M2 3h12v10H2zM6 3v10M10 3v10'), h('span', null, tt('Sütunlar')), q.hidden ? h('em', null, tt`${q.hidden} gizli`) : null);
  const watch = el => { drawn.set(el, { now, was, again }); return el; };
  // Gizli sütun varken CSV neyi vereceğini sorar; yoksa hemen iner
  const csv = (at, send) => q.hidden ? menu(at, [{ head: tt('CSV olarak indir') }, { label: tt`Görünen ${q.cols.filter(c => c.label).length} sütun`, run: () => send(q.cols) }, { label: tt`Bütün ${base.filter(c => c.label).length} sütun`, run: () => send(base) }]) : send(q.cols);
  return { cols: q.cols, hidden: q.hidden, base, button, watch, csv };
}

function panel(at, b, base, k, app) {
  shut();
  const put = v => save(app, { cols: { [k]: v } }).catch(e => toast(e.message, 'bad')), cur = () => choose(base, app.settings.cols[k]), natural = JSON.stringify(choose(base).all.map(c => c.id));
  const store = (all, off) => { const o = all.map(c => c.id), hid = [...off]; put(!hid.length && JSON.stringify(o) === natural ? null : { h: hid, o: JSON.stringify(o) === natural ? [] : o, t: b.title || '' }); draw(); };
  const flip = (id, show) => { const q = cur(); if (show) q.off.delete(id); else q.off.add(id); store(q.all, q.off); }, go = (i, d) => { const q = cur(), j = i + d; if (j >= 0 && j < q.all.length) store(moved(q.all, i, j), q.off); };
  const list = h('div', { class: 'stl' }), foot = h('div', { class: 'stf' }), box = h('div', { class: 'stp', role: 'dialog', 'aria-label': tt`Sütunlar: ${b.title || ''}` }, h('div', { class: 'mh' }, tt('Sütunlar'), b.title ? h('span', null, ' · ' + b.title) : null), list, foot);
  const arrow = (id, i, d, dis) => h('button', { class: 'ib', 'data-k': id + d, disabled: dis, 'aria-label': d < 0 ? tt('Sola al') : tt('Sağa al'), 'data-tip': d < 0 ? tt('Bir sola al (Alt+↑)') : tt('Bir sağa al (Alt+↓)'), onclick: () => go(i, d) }, icon(d < 0 ? 'M4 10l4-4 4 4' : 'M4 6l4 4 4-4'));
  function draw() {
    const a = document.activeElement, foc = box.contains(a) ? a.dataset.k : null, q = cur(), top = list.scrollTop;
    clear(list).append(h('label', { class: 'stk' }, h('input', { type: 'checkbox', checked: true, disabled: true }), base[0].label || tt('İlk sütun'), h('i', null, tt('hep durur'))),
      ...q.all.map((c, i) => h('div', { class: 'str', 'data-i': i }, h('span', { class: 'tut', 'aria-hidden': 'true' }, '⠿'), h('label', { 'data-tip': c.tip || null }, h('input', { type: 'checkbox', 'data-k': c.id, checked: !q.off.has(c.id), onchange: e => flip(c.id, e.target.checked) }), h('span', null, c.label, c.top ? h('i', null, c.top) : null)), arrow(c.id, i, -1, !i), arrow(c.id, i, 1, i === q.all.length - 1))));
    clear(foot).append(h('button', { class: 'bt', 'data-k': '.sifir', disabled: !app.settings.cols[k], onclick: () => { put(null); draw(); } }, tt('Varsayılana dön')), h('button', { class: 'bt', 'data-k': '.kapat', onclick: () => shut(true) }, tt('Kapat')));
    list.scrollTop = top;
    if (foc) { const e = box.querySelector(`[data-k="${CSS.escape(foc)}"]`); (e && !e.disabled ? e : e?.closest('.str')?.querySelector('input') || foot.lastChild).focus({ preventScroll: true }); document.activeElement.scrollIntoView?.({ block: 'nearest' }); }
  }
  box.addEventListener('keydown', e => {
    const r = e.target.closest?.('.str'), d = { ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); shut(true); }
    else if (e.key === 'Tab') { const xs = [...box.querySelectorAll('input:enabled,button:enabled')], z = e.shiftKey ? xs[0] : xs.at(-1); if (document.activeElement === z) { e.preventDefault(); (e.shiftKey ? xs.at(-1) : xs[0]).focus(); } }
    else if (d && r) { e.preventDefault(); if (e.altKey) { e.target.closest('.str').querySelector('input').focus(); go(+r.dataset.i, d); } else { const xs = [...list.querySelectorAll('.str input')], i = xs.indexOf(r.querySelector('input')); xs[(i + d + xs.length) % xs.length].focus(); } }
  });
  sortable(list, '.str', { grip: '.tut', done: (i, j) => { const q = cur(); store(moved(q.all, i, j), q.off); } });
  win = { k, box }; draw(); document.body.append(box);
  const r = at.getBoundingClientRect(), m = box.getBoundingClientRect();
  box.style.left = Math.max(6, Math.min(r.right - m.width, innerWidth - m.width - 6)) + 'px'; box.style.top = (r.bottom + m.height > innerHeight - 6 ? Math.max(6, r.top - m.height - 2) : r.bottom + 2) + 'px';
  (list.querySelector('.str input') || foot.lastChild).focus();
}
