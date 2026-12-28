// Ekranlar arasındaki yol: panelin üstündeki sekmeler ve bütün ekranların menüsü.
// Hangi sembolde neyin çalıştığını ve adları sunucu bilir (bt/fn/_yol.py, yanıtın `yol` alanı); burada yalnız çizilir.
import { clear, h, rove } from '../core/dom.js';
import { fold } from '../core/fmt.js';
import { on } from '../core/net.js';
import { close, kutu } from './menu.js';
import { hide } from './tip.js';
import { tt } from '../core/dil.js';

const EN_COK = 7;          // satırda duran sekme; kalanı "Diğer" menüsünde
const tel = matchMedia('(max-width:760px)');
const yeni = e => ({ split: e.metaKey || e.ctrlKey });
const olcu = new ResizeObserver(xs => { for (const x of xs) x.target.yol?.boy(x.contentRect.width, x.contentRect.height); });

export class Sekmeler {
  constructor(p) {
    this.p = p; this.key = ''; p.el.yol = this;
    this.sc = h('div', { class: 'sks', role: 'tablist', 'aria-label': tt('Bağlı ekranlar') });
    this.el = h('nav', { class: 'sek', hidden: true, 'aria-label': tt('Ekran sekmeleri') }, this.sc, h('button', { class: 'skh', 'aria-haspopup': 'menu', 'data-tip': tt('Bütün ekranlar, aranabilir'), onclick: e => ekranlar(p, e.currentTarget) }, tt('Daha fazla'), ' ▾'));
    // Tek Tab durağı: oklar gezdirir, Enter açar. Odağı gezdirmek ekranı değiştirmez, her ok bir ekran yüklemesin
    this.sc.addEventListener('keydown', e => {
      const xs = [...this.sc.children], i = xs.indexOf(document.activeElement), j = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: xs.length - 1 }[e.key];
      if (j == null || i < 0 || e.altKey || e.ctrlKey || e.metaKey) return;
      e.preventDefault(); const b = xs[(j + xs.length) % xs.length]; xs[i].tabIndex = -1; b.tabIndex = 0; b.focus({ preventScroll: true }); this.getir(b);
    });
    this.sc.addEventListener('wheel', e => { if (this.sc.scrollWidth > this.sc.clientWidth && Math.abs(e.deltaY) > Math.abs(e.deltaX)) { e.preventDefault(); this.sc.scrollLeft += e.deltaY; } }, { passive: false });
    this.sc.addEventListener('scroll', () => this.kenar(), { passive: true });
    olcu.observe(p.el);
  }
  draw() {
    const hep = this.p.doc?.yol?.sekme || [], xs = hep.filter((x, i) => i < EN_COK || x.code === this.p.st.fn), key = JSON.stringify(xs.map(x => [x.code, x.label, x.cmd]));
    this.el.hidden = !xs.length;
    if (key !== this.key) {          // aynı satır yeniden çizilmez: kaydırma yeri ve odak kalır
      this.key = key; const odak = this.sc.contains(document.activeElement);
      clear(this.sc).append(...xs.map(x => h('button', { role: 'tab', 'data-c': x.code, 'data-tip': kodAd(this.p.app, x.code), onclick: e => x.code === this.p.st.fn && !yeni(e).split ? this.p.body.scrollTo({ top: 0 }) : this.p.open(x.cmd, yeni(e)) }, x.label)));
      this.sec(this.p.st.fn); if (odak) this.sc.querySelector('[tabindex="0"]')?.focus({ preventScroll: true });
    } else this.sec(this.p.st.fn);
  }
  // Açılan ekran yanıt beklenmeden seçili görünür
  sec(kod) {
    const xs = [...this.sc.children], b = xs.find(x => x.dataset.c === kod);
    for (const x of xs) { x.setAttribute('aria-selected', String(x === b)); x.tabIndex = x === (b || xs[0]) ? 0 : -1; }
    if (b) this.getir(b); this.kenar();
  }
  getir(b) { const s = this.sc, a = b.offsetLeft - 28, z = b.offsetLeft + b.offsetWidth + 28; if (a < s.scrollLeft) s.scrollLeft = a; else if (z > s.scrollLeft + s.clientWidth) s.scrollLeft = z - s.clientWidth; }
  kenar() { const s = this.sc, n = s.scrollWidth - s.clientWidth; s.classList.toggle('sol', s.scrollLeft > 2); s.classList.toggle('sag', s.scrollLeft < n - 2); }
  // Kalabalık düzende satır önce küçülür, çok küçük panelde gizlenir; telefonda panel tek başınadır
  boy(w, t) {
    this.el.classList.toggle('kucuk', !tel.matches && (t < 440 || w < 520)); this.el.classList.toggle('yok', !tel.matches && (t < 290 || w < 300));
    const b = this.sc.querySelector('[aria-selected=true]'); if (b) this.getir(b); this.kenar();
  }
  bitir() { olcu.unobserve(this.p.el); }
}

// Kişiselleştir'deki "sekmeleri göster" seçimi
export function sekmeGoster(app) { const f = v => document.documentElement.classList.toggle('sekmesiz', v?.tabs === false); f(app.settings); on('ayar', d => f(d.v)); }

// Ekranın görünen kodu: arayüz Türkçe değilse kodu Türkçe olan ekran İngilizce adıyla yazar (AYAR → SETTINGS); ikisi de komut olarak çalışır
export const kodAd = (app, c) => app.fns.get(c)?.kod || c;

// -- bütün ekranlar --
const puan = (q, f, ad) => { const u = q.toUpperCase(), t = fold(`${f.title} ${ad || ''}`), al = (f.alias || []).map(fold); return f.code === u ? 0 : f.code.startsWith(u) ? 1 : al.some(a => a.startsWith(q)) ? 2 : t.split(/[^\p{L}\d]+/u).some(w => w.startsWith(q)) ? 3 : q.length > 2 && t.includes(q) ? 4 : q.length > 2 && fold(f.desc).includes(q) ? 5 : 9; };
export function ekranlar(p, at) {
  const A = p.app, y = p.doc?.sym, Y = p.doc?.yol || {}, fs = [...new Set(A.fns.values())], ad = new Map((Y.sekme || []).map(x => [x.code, x.label]));
  const acar = f => !y ? !f.kinds : y.kind === 'X' ? Y.ilk?.includes(f.code) : (f.kinds || f.opt)?.includes(y.kind) && !Y.yok?.includes(f.code);
  const git = (f, e) => { close(); const x = Y.sekme?.find(x => x.code === f.code), s = acar(f) && y ? y.sym : ''; if (x) p.open(x.cmd, yeni(e)); else if (yeni(e).split) p.open({ fn: f.code, s }, { split: true }); else p.go({ fn: f.code, s }); };
  const dug = f => h('button', { role: 'menuitem', class: f.code === p.st.fn ? 'on' : null, 'data-tip': f.desc || null, onclick: e => git(f, e) }, h('b', null, kodAd(A, f.code)), h('span', null, ad.get(f.code) || f.title));
  const grup = (b, xs, c) => xs.length ? h('div', { class: 'eg ' + (c || ''), role: 'group', 'aria-label': b }, h('div', { class: 'mh' }, b), xs.map(dug)) : null;
  const is = (l, run, hint) => h('button', { role: 'menuitem', onclick: () => { close(); run(); } }, l, hint ? h('i', null, hint) : null);
  const ilk = (Y.ilk || []).map(c => A.fns.get(c)).filter(f => f && acar(f)), hep = fs.filter(acar), kalan = hep.filter(f => !ilk.includes(f)), gr = [...new Set(kalan.map(f => f.grp))];
  const list = h('div', { class: 'el' }), q = h('input', { class: 'in', type: 'search', spellcheck: 'false', autocomplete: 'off', 'aria-label': tt('Ekran ara'), placeholder: tt('Ekran ara: değer, temettü, risk, harita…') });
  const m = h('div', { class: 'mn ek', role: 'menu', 'aria-label': tt('Bütün ekranlar') }, h('div', { class: 'eq' }, q), list,
    A.fav && p.doc ? h('div', { class: 'ey' }, is(A.fav.index(p) < 0 ? tt('Favorilere ekle') : tt('Favorilerden çıkar'), () => A.fav.toggle(p)), is(tt('Kişiselleştir'), () => p.open('AYAR'), 'AYAR'), is(tt('Bu sekmeyi düzen olarak sakla…'), () => A.duzen.keep())) : null);
  const ciz = () => {
    const t = fold(q.value.trim()); clear(list);
    if (!t) list.append(...[grup(y ? tt`${y.code} için en çok işe yarayanlar` : tt('En çok işe yarayanlar'), ilk, 'ilk'), h('div', { class: 'eo' }, gr.map(g => grup(g, kalan.filter(f => f.grp === g))))].filter(Boolean));
    else {
      const bul = xs => xs.map(f => [puan(t, f, ad.get(f.code)), f]).filter(x => x[0] < 9).sort((a, b) => a[0] - b[0]).map(x => x[1]), a = bul(hep), b = y ? bul(fs.filter(f => !acar(f) && !f.kinds)) : [];
      list.append(...[grup(y ? y.code : tt('Ekranlar'), a, 'ilk'), grup(tt('Sembolsüz ekranlar'), b, 'ilk'), a.length + b.length ? null : h('div', { class: 'mh' }, tt('Uyan ekran yok. Başka bir sözcük dene.'))].filter(Boolean));
    }
    tek();
  };
  const tek = rove(m, '.el button,.ey button');
  q.addEventListener('input', ciz);
  // Yazmaya her yerden başlanır; aşağı ok sonuçlara iner, ilk satırdan yukarı ok aramaya döner
  m.addEventListener('keydown', e => {
    const b = m.querySelector('.el button');
    if (e.target === q) { if (e.key === 'ArrowDown') { e.preventDefault(); b?.focus(); } else if (e.key === 'Enter' && q.value.trim()) { e.preventDefault(); b?.click(); } e.stopPropagation(); if (e.key === 'Escape') { close(); at.focus?.(); } return; }
    if (e.key === 'ArrowUp' && e.target.getBoundingClientRect().top < b.getBoundingClientRect().top + 4) { e.preventDefault(); e.stopPropagation(); q.focus(); }
    else if (e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.stopPropagation(); q.focus(); }
  }, true);
  m.addEventListener('focusout', e => { if (e.relatedTarget && !m.contains(e.relatedTarget)) close(); });
  ciz(); hide();
  if (kutu(at, m)) (tel.matches ? m.querySelector('.el button') : q)?.focus({ preventScroll: true });
}
