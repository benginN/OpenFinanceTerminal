// Çalışma alanı: sekmeler, bölünebilir paneller, bağ grupları. Düzen adres çubuğunda, tarayıcıda ve sunucuda saklanır.
import { h, clear, debounce } from '../core/dom.js';
import { Panel } from './panel.js';
import { post } from '../core/net.js';
import { tt, ttk } from '../core/dil.js';

const P = (fn, s = '', l = 0, p = {}) => ({ st: { fn, s, l, p } });
export const DEFAULT = { cur: 0, tabs: [
  { n: ttk('Piyasa'), root: P('TOP') },
  { n: ttk('Hisse'), root: { k: 'h', w: [1, 1], c: [P('DES', 'EQ:THYAO', 1), { k: 'v', w: [3, 2], c: [P('GP', 'EQ:THYAO', 1), P('KAP', 'EQ:THYAO', 1)] }] } },
  { n: ttk('Makro'), root: { k: 'h', w: [1, 1], c: [P('ECO'), P('WEI')] } },
  { n: ttk('Portföy'), root: P('PORT') },
] };
// Hisse sekmesi Türkiye dışında kullanıcının ülkesinden bilinen bir şirketle ve bildirimler yerine haberlerle başlar
export function ulkeyle(ev) { if (!ev?.sym || ev.id === 'TR') return; const [a, b] = DEFAULT.tabs[1].root.c; for (const x of [a, ...b.c]) x.st.s = ev.sym; b.c[1].st.fn = 'N'; }

export class Workspace {
  constructor(app, el) { this.app = app; this.el = el; this.tabs = []; this.cur = 0; this.map = new WeakMap(); this.save = debounce(() => this._save(), 600); }
  get tab() { return this.tabs[this.cur]; }
  // Düzen verisi → canlı düğümler
  _live(n) { if (n.st) { const p = new Panel(this.app, n.st); return { p }; } return { k: n.k === 'v' ? 'v' : 'h', w: n.w || n.c.map(() => 1), c: n.c.map(x => this._live(x)) }; }
  _dump(n) { return n.p ? { st: { fn: n.p.st.fn, s: n.p.st.s, a: n.p.st.a, l: n.p.st.l, p: n.p.st.p } } : { k: n.k, w: n.w.map(x => +x.toFixed(3)), c: n.c.map(x => this._dump(x)) }; }
  // f: sekmede kaçıncı panelin etkin olduğu. Saklanmazsa yenilenen sayfa adresteki ekranı ilk panele açar, oradakini siler.
  dump() { return { cur: this.cur, tabs: this.tabs.map(t => ({ n: t.n, d: t.d, f: t.root ? this._panels(t.root).indexOf(t.f) : t.i, root: t.root ? this._dump(t.root) : t.raw })) }; }
  restore(v) {
    for (const t of this.tabs) if (t.root) this._panels(t.root).forEach(p => p.destroy());
    const ok = Array.isArray(v?.tabs) && v.tabs.length && v.tabs.every(t => t?.root);
    this.tabs = (ok ? v : DEFAULT).tabs.map(t => ({ n: t.n, d: t.d, raw: t.root, i: t.f, root: null, f: null }));
    this.cur = ok ? Math.min(v.cur || 0, this.tabs.length - 1) : 0; this.max = null;
    this.show(this.cur, true);
  }
  show(i, quiet) {
    this.cur = i; const t = this.tab; this.max = null;
    if (!t.root) { try { t.root = this._live(t.raw); } catch (e) { console.error(e); t.root = this._live(P('TOP')); } }
    const ps = this._panels(t.root);
    if (!t.f || !ps.includes(t.f)) t.f = ps[t.i] || ps[0];
    this.render();
    for (const p of ps) if (!p.doc) p.load({ fresh: true }); else if (p.dirty) p.load({ auto: true });
    this.app.drawTabs?.();
    if (!quiet) this.changed(t.f);
  }
  _panels(n) { return n.p ? [n.p] : n.c.flatMap(x => this._panels(x)); }
  panels() { return this.tabs.flatMap(t => t.root ? this._panels(t.root) : []); }
  visible() { return this.tab?.root ? (this.max ? [this.max] : this._panels(this.tab.root)) : []; }
  count() { return this.tab?.root ? this._panels(this.tab.root).length : 1; }
  get active() { return this.tab?.f; }
  focus(p) { if (!this.tab || this.tab.f === p) return; this.tab.f = p; for (const q of this._panels(this.tab.root)) q.el.classList.toggle('on', q === p); this._hash(true); }

  render() {
    const t = this.tab, tops = new Map(this._panels(t.root).map(p => [p, p.body.scrollTop]));
    const build = n => {
      if (n.p) { n.p.el.classList.toggle('on', n.p === t.f); return n.p.el; }
      const e = h('div', { class: 'sp ' + n.k });
      n.c.forEach((c, i) => { if (i) e.append(this._gutter(n, i, e)); const x = build(c); x.style.flex = `${n.w[i]} 1 0`; e.append(x); });
      return e;
    };
    clear(this.el).append(this.max ? this.max.el : build(t.root));
    if (this.max) this.max.el.style.flex = '1 1 0'; else if (t.root.p) t.root.p.el.style.flex = '1 1 0';
    this.el.classList.toggle('one', this.count() === 1 || !!this.max);
    for (const [p, y] of tops) { p.body.scrollTop = y; p.drawHead(); }
  }
  _gutter(n, i, box) {
    const g = h('div', { class: 'gut', role: 'separator', tabindex: 0, 'aria-label': tt('Panel boyutu'), 'aria-orientation': n.k === 'h' ? 'vertical' : 'horizontal' });
    const apply = () => { [...box.children].filter(x => !x.classList.contains('gut')).forEach((x, j) => { x.style.flex = `${n.w[j]} 1 0`; }); };
    const move = d => { const s = n.w[i - 1] + n.w[i], a = Math.max(s * .08, Math.min(s * .92, n.w[i - 1] + d)); n.w[i - 1] = a; n.w[i] = s - a; apply(); };
    g.addEventListener('pointerdown', e => {
      e.preventDefault(); g.setPointerCapture(e.pointerId); g.classList.add('on');
      const hz = n.k === 'h', r = box.getBoundingClientRect(), tot = n.w.reduce((a, c) => a + c, 0), px = hz ? r.width : r.height; let at = hz ? e.clientX : e.clientY;
      const mv = ev => { const q = hz ? ev.clientX : ev.clientY; move((q - at) / px * tot); at = q; }, up = () => { g.classList.remove('on'); g.removeEventListener('pointermove', mv); this.save(); };
      g.addEventListener('pointermove', mv); g.addEventListener('pointerup', up, { once: true }); g.addEventListener('lostpointercapture', up, { once: true });
    });
    g.addEventListener('dblclick', () => { n.w = n.w.map(() => 1); apply(); this.save(); });
    g.addEventListener('keydown', e => { const k = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key]; if (k) { e.preventDefault(); e.stopPropagation(); move(k * .05); this.save(); } });
    return g;
  }
  _parent(n, p, up = null, i = 0) { if (n.p) return n.p === p ? [n, up, i] : null; for (let j = 0; j < n.c.length; j++) { const r = this._parent(n.c[j], p, n, j); if (r) return r; } return null; }
  split(p, dir, st) {
    if (this.count() >= 12) { this.app.toast(tt('Bir sekmede en çok 12 panel açılabilir'), 'bad'); return null; }
    const [n, up, i] = this._parent(this.tab.root, p), np = new Panel(this.app, st || { ...JSON.parse(JSON.stringify(p.st)) }), x = { p: np };
    this.max = null;
    if (up && up.k === dir) { up.c.splice(i + 1, 0, x); up.w[i] /= 2; up.w.splice(i + 1, 0, up.w[i]); }
    else { const s = { k: dir, w: [1, 1], c: [{ p: n.p }, x] }; if (up) up.c[i] = s; else this.tab.root = s; }
    this.tab.f = np; this.render(); np.load({ fresh: true }); this.changed(np); np.body.focus({ preventScroll: true });
    return np;
  }
  close(p) {
    if (this.count() < 2) return;
    const [, up, i] = this._parent(this.tab.root, p); this.max = null;
    up.c.splice(i, 1); up.w.splice(i, 1); p.destroy();
    if (up.c.length === 1) { const q = up.c[0], f = (n, u, j) => { if (n === up) { if (u) u.c[j] = q; else this.tab.root = q; return true; } return !n.p && n.c.some((c, k) => f(c, n, k)); }; f(this.tab.root, null, 0); }
    if (this.tab.f === p) this.tab.f = this._panels(this.tab.root)[0];
    this.render(); this.changed(this.tab.f); this.active.body.focus({ preventScroll: true });
  }
  toggleMax(p) { this.max = this.max === p ? null : p; this.render(); p.body.focus({ preventScroll: true }); }
  move(d) { const xs = this.visible(), i = xs.indexOf(this.active), p = xs[(i + d + xs.length) % xs.length]; if (p) { this.focus(p); p.body.focus({ preventScroll: true }); } }
  follow(src) { for (const p of this._panels(this.tab.root)) if (p !== src && p.st.l === src.st.l && p.st.s !== src.st.s && (this.app.fns.get(p.st.fn)?.kinds || (p.st.s && this.app.fns.get(p.st.fn)?.opt))) p.go({ fn: p.st.fn, s: src.st.s, p: p.st.p }, { silent: true }); }

  addTab() { this.tabs.push({ n: ttk('Yeni'), raw: P('TOP'), root: null, f: null }); this.show(this.tabs.length - 1); }
  closeTab(i) { if (this.tabs.length < 2) return; const t = this.tabs[i]; if (t.root) this._panels(t.root).forEach(p => p.destroy()); this.tabs.splice(i, 1); this.show(Math.min(this.cur > i ? this.cur - 1 : this.cur, this.tabs.length - 1)); }
  rename(i, n) { n = n.trim().slice(0, 24); if (n && n !== tt(this.tabs[i].n)) this.tabs[i].n = n; this.app.drawTabs?.(); this.save(); }

  // Kayıtlı düzen kendi sekmesinde açılır; daha önce açıldıysa o sekme düzenin saklanan haline döner. Bağ addan değil d alanından kurulur: aynı adı taşıyan başka bir sekmeye dokunulmaz.
  put(n, raw) { const t = { n, d: n, raw: this.plain(raw), root: null, f: null }, i = this.tabs.findIndex(x => x.d === n); if (i >= 0 && this.tabs[i].root) this._panels(this.tabs[i].root).forEach(p => p.destroy()); if (i < 0) this.tabs.push(t); else this.tabs[i] = t; this.show(i < 0 ? this.tabs.length - 1 : i); }
  plain(n) { return n.st ? { st: { fn: n.st.fn, s: n.st.s || '', a: n.st.a || '', l: n.st.l || 0, p: { ...n.st.p } } } : { k: n.k === 'v' ? 'v' : 'h', w: (n.w || n.c.map(() => 1)).map(x => +x.toFixed(3)), c: n.c.map(x => this.plain(x)) }; }
  tree(i) { const t = this.tabs[i]; return this.plain(t.root ? this._dump(t.root) : t.raw); }

  cmdOf(p) { return p ? [p.st.s, p.st.fn, p.st.a].filter(Boolean).join(' ') : ''; }
  _hash(replace) { const u = '#' + encodeURIComponent(this.cmdOf(this.active)).replaceAll('%20', '+').replaceAll('%3A', ':'); if (replace) history.replaceState({ ws: this.dump() }, '', u); else history.pushState({ ws: this.dump() }, '', u); }
  changed(p, minor) { this._hash(minor); this.app.title(); this.save(); }
  // Sayfa yenilenince önce tarayıcı geçmişindeki düzen okunur; boyut ve ad değişikliği oraya da yazılmalı
  _save() { if (this.active) this._hash(true); const v = { ...this.dump(), t: Date.now() }; try { localStorage.setItem('bt.ws', JSON.stringify(v)); } catch { /* yer yok */ } post('ws', { ws: v }).catch(() => {}); }
}
