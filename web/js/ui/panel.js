// Panel: bir ekranı çalıştırır, sonucu çizer. Hatası kendi içinde kalır, öteki panelleri etkilemez.
import { h, clear, icon, IC, debounce } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { came, get, on } from '../core/net.js';
import { calm } from './bas.js';
import * as blocks from './blocks.js';
import { hide } from './tip.js';
import { menu } from './menu.js';
import { Sekmeler, ekranlar, kodAd } from './yol.js';
import { Help } from './help.js';
import { shut } from './sutun.js';
import { kod, tt } from '../core/dil.js';

const DIS = { pre: tt('Seans öncesi'), post: tt('Kapanış sonrası') };
const STAT = { live: tt('canlı'), delayed: tt('gecikmeli'), eod: tt('kapanış'), stale: tt('eski') };
let uid = 0;

export class Panel {
  constructor(app, st) {
    this.app = app; this.id = ++uid; this.st = this.norm({ fn: 'TOP', s: '', a: '', p: {}, l: 0, ...st }); this.back = []; this.fwd = []; this.states = {}; this.mods = []; this.last = 0; this.dirty = true;
    this.head = h('div', { class: 'ph' }); this.ctl = h('div', { class: 'pc', hidden: true }); this.body = h('div', { class: 'pb', tabindex: -1 });
    this.el = h('section', { class: 'pn', 'aria-label': tt('Panel') }, this.head, this.ctl, this.body); this.sek = new Sekmeler(this); this.head.after(this.sek.el);
    this.el.addEventListener('pointerdown', () => app.ws.focus(this), true);
    this.el.addEventListener('focusin', () => app.ws.focus(this));
    this.body.append(h('div', { class: 'sk0' }), h('div', { class: 'sk0', style: { width: '55%' } }), h('div', { class: 'sk0', style: { width: '70%' } }));
    this.drawHead();
  }
  get fn() { return this.st.fn; }
  // Sonraki komutun devralacağı sembol: ekran açılamadıysa ondan önceki, tanınmayan yazım değil
  get sym() { return this.doc?.error && !this.doc.sym && this.doc.fn === this.st.fn ? this.good || '' : this.st.s; }
  norm(st) { st.fn = this.app.fns.get(st.fn)?.code || st.fn; return st; }          // kodu değişen ekran saklı düzende eski adıyla durabilir

  // Yeni ekrana geçiş. Önceki ekran geri düğmesi için saklanır.
  go(n, opt = {}) {
    const old = JSON.stringify(this.st), next = this.norm({ ...this.st, p: {}, a: '', ...n });
    if (!opt.silent && this.doc) { this.back.push(old); if (this.back.length > 40) this.back.shift(); this.fwd = []; }
    if (next.fn !== this.st.fn || next.s !== this.st.s) this.states = next.fn === this.st.fn ? this.states : {};
    const moved = next.fn !== this.st.fn;
    if (moved || this.help?.over) this.help?.close(false);
    const top = moved || next.a !== this.st.a;          // aynı ekranın başka bölümü de baştan okunur
    this.st = next; this.load({ fresh: moved, top });
    if (!opt.silent) { this.app.ws.changed(this); if (this.st.l && n.s) this.app.ws.follow(this); }
  }
  step(dir) { const a = dir < 0 ? this.back : this.fwd, b = dir < 0 ? this.fwd : this.back; if (!a.length) return; b.push(JSON.stringify(this.st)); this.st = JSON.parse(a.pop()); this.states = {}; this.help?.close(false); this.load({ fresh: true }); this.app.ws.changed(this); }
  setParam(k, v) { this.st.p = { ...this.st.p, [k]: v }; this.load(); this.app.ws.changed(this, true); }

  async load(opt = {}) {
    this.ac?.abort(); const ac = this.ac = new AbortController();
    this.el.classList.add('busy'); this.dirty = false;
    if (opt.fresh) { this.drawHead(); this.sek.sec(this.st.fn); shut(); }          // geri tuşuyla başka ekrana geçince öncekinin sütun penceresi açık kalmasın
    const t0 = performance.now();
    try {
      const d = await get('fn/' + encodeURIComponent(this.st.fn), { s: this.st.s, a: this.st.a, ...this.st.p }, ac.signal);
      await calm(); if (ac !== this.ac) return;
      this.last = Date.now(); this.watch(d.wait, t0);
      if (d.error && this.doc && !this.doc.error && opt.auto && this.doc.fn === d.fn) { this.stale = d.error.msg; this.drawHead(); return; }   // arka plan yenilemesi başarısızsa eldeki ekran kalır
      this.stale = null; this.doc = d;
      if (d.sym && d.sym.sym !== this.st.s) { this.st.s = d.sym.sym; if (this.app.ws?.active === this) this.app.ws.changed(this, true); }      // adres ve saklanan düzen yazılanı değil bulunan sembolü taşısın
      if (d.a != null) this.st.a = d.a;
      if (d.p) this.st.p = { ...this.st.p, ...d.p };          // seçili dilde yazılan ölçütün programdaki hali: düzende ve adreste o durur
      if (!d.error || d.sym) this.good = this.st.s;
      this.draw(opt);
    } catch (e) {
      if (e.name === 'AbortError') return;
      if (opt.auto && this.doc) { this.stale = e.message; this.drawHead(); return; }
      this.doc = { fn: this.st.fn, title: this.app.fns.get(this.st.fn)?.title || this.st.fn, error: { msg: e.message, hint: e.hint, retry: true }, controls: [], src: [] };
      this.draw(opt);
    } finally { if (ac === this.ac) this.el.classList.remove('busy'); }
  }
  open(cmd, opt = {}) { hide(); this.app.exec(cmd, { panel: this, ...opt }); }
  // Sunucu eldeki veriyle hemen yanıt verir, eskiyeni arkada indirir (doc.wait). Gelince yalnız onu bekleyen panel yenilenir.
  watch(ks, t0) {
    clearTimeout(this.lt); clearTimeout(this.wt); this.lt = 0; this.waits = new Set(ks || []);
    if (this.waits.size) this.wt = setTimeout(() => { this.waits.clear(); this.drawHead(); }, 90000);
    for (const k of ks || []) { const c = came.get(k); if (c && c[0] >= t0) this.arrive(k, c[1]); }
  }
  arrive(k, fresh) {
    if (!this.waits?.delete(k)) return;
    if (!this.waits.size) this.drawHead();
    if (!fresh && !this.lt) return;
    clearTimeout(this.lt); this.lt = setTimeout(() => { this.lt = 0; if (document.hidden || !this.app.ws.visible().includes(this)) { this.dirty = true; this.last = 0; } else this.load({ auto: true }); }, this.waits.size ? 2500 : 200);
  }

  draw(opt = {}) {
    const d = this.doc, top = this.body.scrollTop, act = document.activeElement, keep = act && this.ctl.contains(act) ? act : null;
    this.drawHead(); this.sek.draw(); this.drawCtl(keep); if (this.app.ws?.active === this) this.app.title();
    if (this.help && !d.error && this.help.s !== (d.sym?.sym || '')) this.help.fill();
    const cu = d.blocks?.length === 1 && d.blocks[0].t === 'custom' ? d.blocks[0] : null;
    if (cu && this.cur?.mod === cu.mod && this.cur.inst?.update) { this.cur.inst.update(cu.data, d); return; }
    // Kullanıcı bir forma yazıyorsa arka plan yenilemesi ekranı silmesin
    if (opt.auto && act && this.body.contains(act) && /INPUT|TEXTAREA|SELECT/.test(act.tagName)) { this.dirty = true; return; }
    // Yeniden çizimde odak aynı denetimde kalır: arka plan yenilemesi klavyeyle gezeni sayfanın başına atmasın
    const kin = act && act !== this.body && this.body.contains(act) ? () => [...this.body.querySelectorAll(act.tagName)].filter(x => x.name === act.name && x.textContent === act.textContent) : null, nth = kin?.().indexOf(act);
    const refocus = () => kin && !this.body.contains(document.activeElement) && (kin()[nth] || this.body).focus({ preventScroll: true });
    this.unmount(); hide(); clear(this.body); this.body.classList.toggle('flush', !!cu?.data?.flush);
    if (d.error) { this.body.append(this.errBox(d.error)); refocus(); return; }
    const bk = { open: (c, o) => this.open(c, o), states: this.states, panel: this, app: this.app };
    for (const w of d.warn || []) this.body.append(h('div', { class: 'nt warn' }, blocks.rich(w, bk)));
    if (cu) this.mount(cu, d);
    else { const b = blocks.all(d.blocks, bk); this.body.append(...b); if (!d.blocks.length) this.body.append(h('div', { class: 'er' }, tt('Gösterilecek kayıt yok'))); }
    if (!cu?.data?.flush) this.body.append(this.srcLine());
    this.body.scrollTop = opt.fresh || opt.top ? 0 : top; refocus();
  }
  async mount(b, d) {
    const slot = this.cur = { mod: b.mod };
    try {
      const m = await import(`/js/panels/${b.mod}.js`);
      if (this.cur !== slot) return;
      const box = h('div', { class: 'cu', style: { display: 'contents' } }); this.body.prepend(box);
      slot.inst = m.mount(box, b.data, { open: (c, o) => this.open(c, o), panel: this, app: this.app, states: this.states, doc: d }) || {};
    } catch (e) { console.error(e); this.body.prepend(h('div', { class: 'nt bad' }, tt`Ekran yüklenemedi: ${e.message}`)); }
  }
  unmount() { for (const m of [this.cur?.inst, ...this.mods]) try { m?.destroy?.(); } catch (e) { console.error(e); } this.cur = null; this.mods = []; }
  destroy() { this.ac?.abort(); clearTimeout(this.lt); clearTimeout(this.wt); this.unmount(); this.sek.bitir(); this.el.remove(); }
  // Bulunduğun ekranın yardımı: ? tuşu ve başlıktaki ? düğmesi
  toggleHelp() { if (this.help) this.help.close(); else if (this.st.fn !== 'HELP') this.help = new Help(this); }
  // Aynı ekran yeni sekmede açık renkle ve kâğıt genişliğinde çizilir, sonra yazdırma penceresi açılır
  print() { const { fn, s, a, p } = this.st; open('/?yazdir=' + encodeURIComponent(JSON.stringify({ fn, s, a, p })), '_blank', 'noopener'); }

  errBox(e) {
    return h('div', { class: 'er' }, h('b', null, e.msg), blocks.rich(e.hint || '', this), e.detail ? h('div', { class: 'mute' }, e.detail) : null,
      e.items?.length ? h('div', { class: 'op' }, e.items.map(x => h('button', { class: 'bt', onclick: v => this.open(x.cmd, { split: v.metaKey || v.ctrlKey }) }, h('span', { class: 'hot' }, x.code), ' ' + x.name))) : null,
      h('div', null, e.retry || e.kind === 'hata' ? h('button', { class: 'bt', onclick: () => this.load() }, tt('Yeniden dene')) : null));
  }
  srcLine() {
    const d = this.doc, m = new Map();
    for (const q of d.src || []) { const k = q.src; if (!m.has(k)) m.set(k, new Set()); const t = [q.as_of ? F.date(q.as_of) : '', q.status && q.status !== 'eod' ? STAT[q.status] || q.status : '', q.note].filter(Boolean).join(', '); if (t) m.get(k).add(t); }
    if (!m.size) return '';
    return h('div', { class: 'src' }, h('b', null, tt('Kaynak:') + ' '), [...m].map(([k, v]) => { const t = [...v].filter(x => ![...v].some(y => y !== x && y.startsWith(x + ', '))); return k + (t.length ? ` (${t.slice(0, 2).join('; ')})` : ''); }).join(' · '));          // günü yalın yazan satır, aynı günü açıklamasıyla yazanın yanında yinelenmez
  }

  // -- başlık --
  drawHead() {
    const d = this.doc?.fn === this.st.fn || this.doc?.error ? this.doc : null, f = this.app.fns.get(this.st.fn), y = d?.sym, q = d?.quote, W = this.app.ws;
    const b = (ic, tip, fn, extra = {}) => h('button', { class: 'ib', 'data-tip': tip, 'aria-label': tip, onclick: e => { e.stopPropagation(); hide(); fn(e); }, ...extra }, icon(IC[ic]));
    const cok = W.count() > 1, ad = y && d.title === f?.title ? y.name : d?.title || f?.title || '';
    clear(this.head).append(...[
      this.back.length ? b('back', tt('Önceki ekran (Alt+←)'), () => this.step(-1)) : null,
      h('button', { class: 'fc', 'aria-haspopup': 'menu', 'data-tip': y ? tt('Bu sembolle açılan öteki ekranlar') : tt('Bütün ekranlar'), onclick: e => ekranlar(this, e.currentTarget) }, kodAd(this.app, this.st.fn)),
      y ? h('button', { class: 'sy', 'data-tip': `${y.name} · ${y.tag}${y.sector ? ' · ' + y.sector : ''}`, onclick: () => this.open(y.sym + ' DES') }, y.code) : null,
      h('span', { class: 'tt' }, ad + (d?.sub ? ' · ' + d.sub : '')),
      q && q.px != null ? h('span', { class: 'q', 'data-q': y.sym }, this.qSpan(q)) : null,
      h('span', { class: 'sp0' }), this.st.l ? h('span', { class: 'lk', 'data-l': this.st.l, 'data-tip': tt('Bağ rengi: aynı renkteki paneller sembolü birlikte değiştirir') }) : null,
      this.waits?.size ? h('span', { class: 'fr wt', 'data-tip': tt('Yeni veri arkada iniyor; gelince ekran kendiliğinden yenilenir.') }, '↻') : null, this.fresh(d),
      this.st.fn === 'HELP' ? null : h('button', { class: 'ib qm', 'data-tip': this.help ? null : tt('Bu ekranın yardımı (?)'), 'aria-label': tt('Bu ekranın yardımı'), 'aria-expanded': String(!!this.help), onclick: e => { e.stopPropagation(); hide(); this.toggleHelp(); } }, '?'),
      b('dots', tt('Panel seçenekleri'), e => this.secenek(e.currentTarget), { 'aria-haspopup': 'menu' }),
      cok ? b('max', W.max === this ? tt('Eski boyut') : tt('Büyüt'), () => W.toggleMax(this)) : null, cok ? b('close', tt('Paneli kapat'), () => W.close(this)) : null].filter(Boolean));
  }
  // Seyrek kullanılan her şey başlıkta değil bu menüde
  secenek(at) {
    const W = this.app.ws, fav = this.app.fav, bag = () => { this.st.l = (this.st.l + 1) % 5; this.drawHead(); W.changed(this, true); };
    menu(at, [this.doc && fav ? { label: fav.index(this) < 0 ? tt('Favorilere ekle') : tt('Favorilerden çıkar'), run: () => fav.toggle(this) } : null,
      { label: tt('Yana böl'), run: () => W.split(this, 'h') }, { label: tt('Alta böl'), run: () => W.split(this, 'v') }, { sep: 1 },
      { label: tt('Yenile'), run: () => this.load() }, { label: tt('Yazdır ya da PDF olarak kaydet'), hint: 'Ctrl+P', run: () => this.print() },
      W.count() > 1 ? { label: this.st.l ? tt('Bağ rengini değiştir') : tt('Öteki panellerle bağla'), run: bag } : null]);
  }
  qSpan(q) { const t = F.tone(q.pct, 'pct'); return [h('b', null, F.px(q.px, q.dec), q.sim ? h('i', null, ' ' + q.sim) : null), h('span', { class: t }, F.pct(q.pct, 2, true)), q.dis ? h('span', { class: 'dis', 'data-tip': tt`${DIS[q.dis.k]}, son kapanışa göre · ${F.dt(q.dis.ts)}` }, DIS[q.dis.k] + ' ', h('b', null, F.px(q.dis.px, q.dec)), ' ', h('span', { class: F.tone(q.dis.pct, 'pct') }, F.pct(q.dis.pct, 2, true))) : null].filter(Boolean); }
  setQuote(q) { if (this.doc?.quote) Object.assign(this.doc.quote, q); const e = this.head.querySelector('.q'); if (e) clear(e).append(...this.qSpan(q)); }
  fresh(d) {
    if (this.stale) return h('span', { class: 'fr stale', 'data-tip': tt`Son yenileme başarısız: ${this.stale} Ekrandaki veri ${F.ago(this.last / 1000)} alındı.` }, tt('⚠ yenilenemedi'));
    if (!d?.src?.length) return '';
    // Çok kaynaklı ekranda tek bir eski fiyat bütün ekranı "eski" yapmaz: çoğunluğun durumu yazılır, eskiler ayrıca sayılır
    const rank = ['stale', 'delayed', 'live', 'eod', ''], old = d.src.filter(x => x.status === 'stale'), few = old.length > 0 && old.length * 2 < d.src.length;
    const w = (few ? d.src.filter(x => x.status !== 'stale') : d.src.slice()).sort((a, b) => rank.indexOf(a.status || '') - rank.indexOf(b.status || ''))[0];
    const last = w.as_of || d.src.map(x => x.as_of).filter(Boolean).sort().pop(), full = [...old, ...d.src.filter(x => x.status !== 'stale')].map(x => [x.src, x.as_of ? F.date(x.as_of) : '', STAT[x.status] || x.status, x.note].filter(Boolean).join(' · ')).join('\n');
    const day = w.status !== 'live' && last ? (kod === 'tr' ? F.date(last).slice(0, 5) : F.short(last)) : '', ad = STAT[w.status];          // telefonda yalnız gün yazar: sığmayan "kapanış 25.12" "k…" diye kesiliyordu
    return h('span', { class: 'fr ' + (w.status || ''), style: { 'white-space': 'pre' }, 'data-tip': full }, ad ? h('span', { class: day ? 'fw' : null }, ad + (day ? ' ' : '')) : null, day, few ? h('b', { class: 'warn' }, tt` · ${old.length} eski`) : null);
  }

  // -- denetimler --
  drawCtl(keep) {
    const cs = this.doc.controls || [], all = () => [...this.ctl.querySelectorAll('button,input,select')], at = all().indexOf(keep); this.ctl.hidden = !cs.length; clear(this.ctl);
    const set = (k, v) => this.setParam(k, v);
    for (const c of cs) {
      const lab = c.label ? h('span', { 'data-tip': c.tip || null }, c.label) : null;
      if (c.type === 'seg') this.ctl.append(h('label', { onclick: e => e.preventDefault() }, lab, h('span', { class: 'seg', role: 'group', 'aria-label': c.label }, c.options.map(([v, l]) => h('button', { type: 'button', name: c.id, 'aria-pressed': String(v === c.value), onclick: () => c.cmd ? this.open(c.cmd.replace('{v}', v)) : set(c.id, v) }, l)))));
      else if (c.type === 'select') this.ctl.append(h('label', null, lab, h('select', { class: 'in', name: c.id, onchange: e => set(c.id, e.target.value) }, c.options.map(([v, l]) => h('option', { value: v, selected: v === c.value }, l)))));
      else if (c.type === 'check') this.ctl.append(h('label', null, h('input', { type: 'checkbox', name: c.id, checked: c.value, onchange: e => set(c.id, e.target.checked ? '1' : '0') }), lab));
      else {
        const v = c.type === 'num' && typeof c.value === 'number' ? F.plain(c.value) : c.type === 'date' ? String(c.value || '').replace(/^(\d{4})(\d\d)(\d\d)$/, '$1-$2-$3') : c.value ?? '';
        const i = h('input', { class: 'in', name: c.id, type: c.type === 'date' ? 'date' : 'text', value: v, spellcheck: 'false', autocomplete: 'off', inputmode: c.type === 'num' ? 'decimal' : null, placeholder: c.hint || null, style: { width: blocks.en(c.w || (c.type === 'num' ? 74 : c.type === 'syms' ? 260 : 130)) } });
        let old = v; const send = () => { if (i.value !== old) { old = i.value; set(c.id, c.type === 'date' ? i.value.replaceAll('-', '') : c.type === 'num' ? F.yolla(i.value) : i.value.trim()); } };
        i.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } }); i.addEventListener('change', send);
        if (c.live) { if (keep?.name === c.id) i.value = keep.value; i.addEventListener('input', debounce(send, 220)); }          // yazdıkça arar; yanıt gelene kadar yazılanlar kaybolmaz
        if (c.min) i.min = c.min; if (c.max) i.max = c.max;
        // günler arasında gezinen oklar (prev, next: denetimin alacağı değer)
        const go = (v, l, t) => 'prev' in c ? h('button', { type: 'button', class: 'ar', disabled: !v, 'aria-label': t, 'data-tip': t, onclick: () => v && set(c.id, v) }, l) : null;
        this.ctl.append(h('span', { class: 'cg' }, h('label', null, lab, i), go(c.prev, '‹', tt('Önceki işlem günü')), go(c.next, '›', tt('Sonraki işlem günü'))));
      }
    }
    if (!keep) return;
    const xs = all(), ad = xs.filter(x => x.name === keep.name), now = [xs[at], ...ad].find(x => x?.name === keep.name && x.textContent === keep.textContent) || ad.find(x => x.ariaPressed === 'true') || ad[0]; if (!now) return;
    (now.disabled ? now.closest('.cg')?.querySelector('input') || now : now).focus(); if (now.type === 'text' && keep.value === now.value) now.setSelectionRange(keep.selectionStart, keep.selectionEnd);
  }
}

// Olaylar geldiğinde yalnız ilgili ve görünen paneller, belirledikleri sıklıkta yenilenir.
export function autoRefresh(app) {
  const kick = debounce(() => { if (document.hidden) return; for (const p of app.ws.visible()) { if (!p.doc) continue; const wait = (p.doc.refresh || 30) * 1000; if (p.dirty && Date.now() - p.last >= wait) p.load({ auto: true }); } }, 250);
  for (const t of ['quotes', 'eod', 'kap', 'snap', 'user', 'alert', 'fin']) on(t, d => { for (const p of app.ws.panels()) if (p.doc?.topics?.includes(t) && (t !== 'fin' || !d?.code || d.code === p.doc.sym?.code)) { p.dirty = true; if (['user', 'eod', 'snap', 'fin'].includes(t)) p.last = 0; } kick(); });
  on('fresh', d => { for (const p of app.ws.panels()) p.arrive(d.key, d.new); });
  document.addEventListener('visibilitychange', kick); setInterval(kick, 5000);
  on('link', ({ up, first }) => { if (up && !first) for (const p of app.ws.visible()) p.load({ auto: !p.doc?.error }); });
  return kick;
}
