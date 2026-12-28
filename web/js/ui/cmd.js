// Komut satırı. "THYAO GP", "altın fiyatı", "garanti grafiği", "TYHAO" gibi yazımları sunucu anlar (bt/fn/_komut.py); açılamayan komutta eski ekran
// yerinde kalır, neden açılmadığı ve yakın seçenekler yazı kutusunun altında çıkar.
import { $, h, clear, debounce } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { get } from '../core/net.js';
import { ke, kod, tt } from '../core/dil.js';
const ad = x => { const f = window.bt?.fns.get(x.code); return f?.kod && f.code === x.code && !/^[A-Z]+:\S+ DES$/.test(x.cmd || '') ? f.kod : x.code; };          // İngilizcede ekranın İngilizce kodu

const up = t => F.fold(t).toUpperCase();
// Kutuya ilk tıklayan ne yazabileceğini görür: kullanıcının ülkesinden bir şirketle, soruların da anlaşıldığını gösteren örnekler
const ornek = (kod, ad) => [[kod, tt('Bir şirketi açar: fiyat, değerleme, bilanço')], [tt`${ad} neden düştü`, tt('Günün hareketinin nedeni')], [tt`${ad} ucuz mu`, tt('Benzerlerine göre fiyatı')], [tt('faiz artarsa ne olur'), tt('Neyi ne kadar etkiler')],
  [tt('strateji test et'), tt('Bir al-sat kuralını geçmişte sınar')], [tt('altın reel getirisi'), tt('Gerçekte kazandırdı mı')], [tt('yükselenler'), tt('Günün en çok yükselenleri ve düşenleri')], [`${kod} GP`, tt('Sembol ve ekran kodu: fiyat grafiği')]];

export class Cmd {
  constructor(app) {
    this.app = app; this.i = $('#cmd-i'); this.l = $('#cmd-l'); this.items = []; this.sel = -1; this.seq = 0; this.hist = []; this.msg = null;
    const { hisse = 'AAPL', sirket = 'Apple' } = app.settings?.ev || {}, ad = (sirket.length > 9 ? hisse : sirket).toLocaleLowerCase(kod); this.orn = ornek(hisse, ad);
    const dar = matchMedia('(max-width:760px)'), yer = () => { this.i.placeholder = dar.matches ? tt('Sor ya da sembol yaz') : tt`Sor ya da sembol yaz: ${hisse} · ${ad} neden düştü`; };          // telefonda kutuya sığan kısa ipucu
    dar.addEventListener('change', yer); yer();
    try { this.hist = JSON.parse(localStorage.getItem('bt.cmd') || '[]'); } catch { /* yok say */ }
    this.fetch = debounce(n => this._ask(n), 60);
    this.i.addEventListener('input', () => this.suggest());
    this.i.addEventListener('focus', () => { this.i.select(); if (!this.msg) this.suggest(); });
    this.i.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== this.i) this.close(); }, 140));
    this.i.addEventListener('keydown', e => this.key(e));
    $('#cmd').addEventListener('submit', e => { e.preventDefault(); this.enter(false); });
    // Terminal alışkanlığı: boşta yazmaya başlayınca harfler komut satırına gider.
    addEventListener('keydown', e => {
      const t = e.target, typing = /INPUT|TEXTAREA|SELECT/.test(t.tagName) || t.isContentEditable;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); this.focus(); return; }
      if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === '/' ) { e.preventDefault(); this.focus(); } else if (/^[\p{L}\d]$/u.test(e.key)) { this.i.value = ''; this.focus(true); }
    });
  }
  focus(keep) { this.i.focus(); if (keep) this.i.setSelectionRange(this.i.value.length, this.i.value.length); else this.i.select(); }
  close() { this.l.hidden = true; this.sel = -1; this.msg = null; this.i.setAttribute('aria-expanded', 'false'); this.i.removeAttribute('aria-activedescendant'); }

  // Metni {fn, s, a} haline getirir. Bağlantılar, favoriler ve adres çubuğu bunu kullanır; kurallar bt/fn/_komut.py parse ile aynıdır.
  parse(text) {
    const t = text.trim().split(/\s+/).filter(Boolean), fns = this.app.fns, is = x => fns.has(up(x)), code = x => fns.get(up(x))?.code;
    if (!t.length) return null;
    const n = t.length - 1; if (code(t[0]) === 'HELP' || code(t[n]) === 'HELP') return { fn: 'HELP', s: '', a: (code(t[0]) === 'HELP' ? t.slice(1) : t.slice(0, n)).join(' ') };
    let k = -1;
    if (t.length === 1) k = is(t[0]) ? 0 : -1;
    else if (is(t[0]) && (!(is(t[1]) && fns.get(up(t[1])).kinds) || fns.get(up(t[0])).text && code(t[1]) !== up(t[1]))) k = 0;          // text: ekran serbest söz alır, "KAP bilanço"
    else { k = t.findIndex((x, j) => j && code(x) === up(x)); if (k < 0) k = t.findIndex((x, j) => j && is(x)); }
    if (k < 0) return { fn: null, s: t.join(' '), a: '' };
    const f = fns.get(up(t[k])), pre = t.slice(0, k), post = t.slice(k + 1);
    if (!f.kinds && !(f.opt && pre.length)) return { fn: f.code, s: '', a: [...pre, ...post].join(' ') };
    if (pre.length) return { fn: f.code, s: pre.join(' '), a: post.join(' ') };
    if (post.length && !/^\d+[A-ZÇĞİÖŞÜa-zçğıöşü]?$/.test(post[0])) return { fn: f.code, s: post[0], a: post.slice(1).join(' ') };
    return { fn: f.code, s: null, a: post.join(' ') };
  }
  remember(t) { t = t.trim(); if (!t) return; this.hist = [t, ...this.hist.filter(x => x.toLowerCase() !== t.toLowerCase())].slice(0, 30); try { localStorage.setItem('bt.cmd', JSON.stringify(this.hist)); } catch { /* yer yok */ } }

  enter(split) { const x = this.items[this.sel], t = this.i.value.trim(); if (x) this.pick(x, split); else if (t) this.run(t, split); }
  pick(x, split) { this.run(x.cmd, split, x.say); }
  // name: geçmişte görünecek yazım
  async run(t, split, name = t) {
    const own = this.app.duzen?.typed(t, split); if (own) { this.done(name); return own(); }          // kullanıcının kısayolu ya da "düzen adı"
    const n = ++this.seq, cur = this.app.ws.active?.sym || '', box = this.i.parentNode; let q;
    box.classList.add('wait');
    try { q = await get('komut', { t, s: cur }); } catch { q = this.parse(t); }          // sunucu yanıt vermiyorsa eldeki kuralla denenir
    box.classList.remove('wait');
    if (n !== this.seq || !q) return;                  // bu arada başka bir şey yazıldı
    if (q.msg) { this.msg = [q.msg, q.hint]; this.items = q.items.map(x => ({ ...x, say: x.code })); this.sel = -1; if (document.activeElement !== this.i) this.i.focus(); return this.draw(); }
    this.done(name); this.app.exec(q, { split });
  }
  done(t) { this.remember(t); this.i.value = ''; this.close(); this.i.blur(); this.app.ws.active?.body.focus({ preventScroll: true }); }

  key(e) {
    if (e.key === 'Escape') { e.preventDefault(); if (!this.l.hidden && this.i.value) { this.i.value = ''; this.suggest(); } else { this.close(); this.i.blur(); } }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { if (!this.items.length) return; e.preventDefault(); const n = this.items.length; this.sel = (this.sel + (e.key === 'ArrowDown' ? 1 : -1) + n + (this.sel < 0 && e.key === 'ArrowUp' ? 1 : 0)) % n; this.draw(); }
    else if (e.key === 'Tab' && !e.shiftKey && !this.l.hidden && this.items.length) { e.preventDefault(); this.i.value = (this.items[Math.max(0, this.sel)].say || '') + ' '; this.suggest(); }
    else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); this.enter(true); }
    else if (e.key === '/' && !this.i.selectionStart && this.i.selectionEnd === this.i.value.length) e.preventDefault();          // kutuyu açan tuş, kutu zaten açıkken metne girmesin
  }
  suggest() {
    this.sel = -1; this.msg = null; const n = ++this.seq;
    if (this.i.value.trim()) return this.fetch(n);
    const help = { cmd: 'HELP', say: 'HELP', code: 'HELP', name: tt('Yardım: ne yazabilirim, hangi ekran ne işe yarar'), tag: 'F1' };
    const son = this.hist.slice(0, 9), orn = son.length ? this.orn.slice(1, 9 - son.length).filter(([x]) => !son.includes(x)) : this.orn;          // geçmiş kısayken altında örnekler durur
    this.items = [...son.map(x => ({ cmd: x, say: x, code: '›', name: x, tag: '' })), ...orn.map(([x, n]) => ({ cmd: x, say: x, code: x, name: n, tag: tt('örnek') })), help]; this.draw();
  }
  async _ask(n) {
    const t = this.i.value; if (n !== this.seq || !t.trim()) return;
    try {
      const r = await get('komut', { t, s: this.app.ws.active?.sym || '', ara: 1 });
      if (n !== this.seq) return;
      // Geçmişte ve Tab ile tamamlamada görünecek yazım: "THYAO GP"; Enter satırında yazılanın kendisi
      const own = this.app.duzen?.suggest(t.trim()) || [], first = own.some(x => x.tag === 'Enter');
      this.items = own.concat(r.items.filter(x => !first || x.tag !== 'Enter').map(x => ({ ...x, say: x.tag === 'Enter' ? x.code === 'HELP' ? 'HELP' : t.trim() : this._say(x.cmd) }))); this.msg = r.msg && !own.length ? [r.msg] : null; this.draw();
    } catch { /* öneri gelmezse komut yine çalışır */ }
  }
  _say(c) { const q = this.parse(c); return [(q.s || '').replace(/^[A-Z]+:/, ''), q.fn === 'DES' && q.s ? '' : this.app.fns.get(q.fn)?.kod || q.fn, this.app.fns.get(q.fn)?.liste ? q.a : ke(q.a)].filter(Boolean).join(' '); }
  draw() {
    const open = document.activeElement === this.i && (this.items.length > 0 || !!this.msg), head = this.msg ? null : !this.i.value.trim() ? (this.hist.length ? tt('Son komutlar') : tt('Ne yazabilirsin?')) : null;
    clear(this.l); this.l.hidden = !open; this.i.setAttribute('aria-expanded', String(open));
    if (this.msg) this.l.append(h('div', { class: 'ac-m', role: 'alert' }, h('b', null, this.msg[0]), this.msg[1] ? ' ' + this.msg[1] : null));
    if (head) this.l.append(h('div', { class: 'ac-h' }, head));
    this.l.style.setProperty('--k', Math.min(22, Math.max(this.i.value ? 11 : 4, ...this.items.map(x => ad(x).length))) + 'ch');          // adlar, en uzun koda göre aynı hizada başlar
    const rows = this.items.map((x, i) => h('div', { class: 'ac', id: 'ac' + i, role: 'option', 'aria-selected': String(i === this.sel), onpointerdown: e => { e.preventDefault(); this.pick(x, e.metaKey || e.ctrlKey); } }, h('b', null, ad(x)), h('span', null, x.name), h('i', { class: x.tag === 'Enter' ? 'en' : null }, x.tag || '')));
    this.l.append(...rows);
    if (this.sel >= 0) { this.i.setAttribute('aria-activedescendant', 'ac' + this.sel); rows[this.sel]?.scrollIntoView({ block: 'nearest' }); } else this.i.removeAttribute('aria-activedescendant');
  }
}
export { up };
