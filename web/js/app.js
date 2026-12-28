// Açılış: ayarlar, çalışma alanı, komut satırı, üst ve alt çubuk.
import { $, h, clear, debounce } from './core/dom.js';
import * as F from './core/fmt.js';
import { get, on, connect } from './core/net.js';
import { Workspace, ulkeyle } from './ui/ws.js';
import { Cmd, up } from './ui/cmd.js';
import { autoRefresh } from './ui/panel.js';
import { apply, install, look } from './ui/tercih.js';
import { favorites } from './ui/favori.js';
import { layouts, opening } from './ui/duzen.js';
import { ribbon } from './ui/serit.js';
import { sekmeGoster } from './ui/yol.js';
import { tur } from './ui/tur.js';
import { fiyatSor } from './ui/fiyat.js';
import { toast } from './ui/toast.js';
import * as tip from './ui/tip.js';
import { tt } from './core/dil.js';
import { tani } from './core/saat.js';

const app = {
  fns: new Map(), toast, link: null,
  // Komutu ilgili panelde çalıştırır. opt: {panel, split}
  exec(text, opt = {}) {
    const q = typeof text === 'string' ? this.cmd.parse(text) : text; if (!q) return;
    let p = opt.panel || this.ws.active;
    // Önceki ekrandan devralınan sembolün türü yeni ekrana uymuyorsa ekran kendi varsayılanıyla açılır: tahvilden BTST'ye geçince hata yerine XU100
    const cur = p.sym, f = this.fns.get(q.fn || 'DES'), odd = q.s == null && f?.default && f.kinds && /^[A-Z]+:/.test(cur) && !f.kinds.includes(cur.split(':')[0]);
    const s = q.s == null ? (odd ? '' : cur) : q.s, st = { fn: q.fn || 'DES', s: s || '', a: q.a || '', p: q.p || {}, l: p.st.l };
    if (opt.split) { this.ws.split(p, p.el.clientWidth > 900 ? 'h' : 'v', { ...st, l: 0 }); return; }
    p.go(st);
  },
  applySettings(v) { F.saatKur(v.zone); apply(this, v); },
  title() { const p = this.ws.active, y = p?.doc?.sym; document.title = p ? tt`${y ? y.code + ' ' : ''}${p.st.fn} · Terminal` : tt('Terminal'); },
};
window.bt = app;

function heads() {
  const load = debounce(async () => {
    if (document.hidden) return;
    const s = [...new Set(app.ws.visible().map(p => p.doc?.quote && p.doc.sym?.sym).filter(Boolean))]; if (!s.length) return;
    try { const m = new Map((await get('quotes', { s: s.join(',') })).q.map(q => [q.sym, q])); for (const p of app.ws.visible()) { const q = m.get(p.doc?.sym?.sym); if (q) p.setQuote(q); } } catch { /* sonraki turda */ }
  }, 500);
  on('quotes', load);
}
let st = null, skew = 0;
// Her zaman görünen durum ışığı; rengini ve sözünü sunucu belirler (bt/model/durum.py)
const isik = q => h('button', { class: 'ld' + (/yesil|gri/.test(q?.renk) ? ' iyi' : ''), 'aria-label': tt`Durum: ${q?.baslik || tt('denetleniyor')}`, 'data-tip': q ? tt`${q.baslik}, ${q.n} denetim` : tt('Durum denetleniyor'), onclick: () => app.exec('DURUM') }, h('span', { class: 'ik', 'data-r': q?.renk || 'gri' }, { yesil: '●', sari: '▲', kirmizi: '■' }[q?.renk] || '○'), q?.sorun || '');
function status() {
  const box = $('#stat');
  const draw = () => {
    if (!st) return; const t = Date.now() / 1000 + skew, odak = box.contains(document.activeElement) && document.activeElement.classList[0];
    clear(box).append(...[
      app.link === false ? h('span', { class: 'bad' }, tt('⚠ sunucuya bağlanılıyor')) : null,
      isik(app.link === false ? null : st.isik),
      h('span', { class: st.state, 'data-tip': tt`${st.borsa}: seans ${F.yer()} saatiyle ${st.open}–${st.close}` + (st.state === 'acik' ? '' : ' · ' + tt`sonraki işlem günü ${F.date(st.next)}`) }, h('span', { class: 'dot' }), st.note || ''),
      h('button', { class: 'clk', 'data-tip': tt`Bütün saatler ${F.yer()} saatiyle yazılır. Değiştirmek için tıkla.`, onclick: () => app.exec('AYAR görünüm') }, F.time(t), h('span', { class: 'yer' }, F.yer())),
      st.unseen ? h('button', { class: 'bell', 'data-tip': tt('Alarmlar'), onclick: () => app.exec('ALRT') }, tt('Alarm'), h('em', null, st.unseen)) : null].filter(Boolean));
    if (odak) box.querySelector('.' + odak)?.focus();
  };
  const said = new Set();
  // Açılışta onarılan ya da çalışırken bozulan dosya: kullanıcı görüp kapatana kadar her açılışta söylenir.
  const notice = () => { for (const n of st?.notice || []) if (!said.has(n) && localStorage.getItem('bt.uyari') !== n) { said.add(n); toast(n, 'bad', { ms: 3600000, click: () => localStorage.setItem('bt.uyari', n) }); } };
  const load = debounce(() => get('status').then(r => { st = r; skew = r.now - Date.now() / 1000; draw(); foot(); notice(); }).catch(() => {}), 200);
  setInterval(draw, 10000); setInterval(load, 60000);
  for (const e of ['eod', 'health', 'alert', 'user', 'snap']) on(e, load);
  on('job', d => { if (!st) return; if (d.done && st.isik?.renk !== 'yesil') load(); const i = st.jobs.findIndex(j => j.name === d.name), j = { name: d.name, title: d.title, p: d.p, note: d.note }; if (!d.done) { if (i < 0) st.jobs.push(j); else st.jobs[i] = j; } else if (i >= 0) st.jobs.splice(i, 1); jobs(); });
  on('link', d => { app.link = d.up; draw(); if (d.up) load(); });
  app.setStatus = r => { st = r; skew = r.now - Date.now() / 1000; draw(); notice(); };
}
let jb;
function jobs() {
  if (!jb || !st) return; clear(jb); const j = st.jobs.filter(x => x.p != null || x.note)[0] || st.jobs[0];
  if (j) jb.append(h('button', { onclick: () => app.exec('SRC') }, `${j.title}`, j.p != null ? h('span', { class: 'pr' }, h('i', { style: { width: Math.round(j.p * 100) + '%' } })) : ' ', j.note || '', st.jobs.length > 1 ? tt` · +${st.jobs.length - 1} iş` : ''));
  else if (st.son) jb.append(tt`Son kapanış ${F.date(st.son)}`);          // kendi ülkesinin borsası; bülten yalnız Borsa İstanbul'dadır
  else if (st.eod && app.settings.ev?.id === 'TR') jb.append(tt`Son bülten ${F.date(st.eod)}`);
}
function foot() {
  const f = $('#foot'); if (f.querySelector('input')) return;      // sekme adı yazılırken çubuk yeniden çizilmez
  const at = [...f.querySelectorAll('button')].indexOf(document.activeElement);
  clear(f);
  app.ws.tabs.forEach((t, i) => {
    const rename = b => {
      const q = h('input', { class: 'in', value: tt(t.n), 'aria-label': tt('Sekme adı'), style: { width: '110px', height: '18px' } }); b.replaceWith(q); q.focus(); q.select();
      q.addEventListener('blur', () => { const v = q.value; q.remove(); app.ws.rename(i, v); }, { once: true });
      q.addEventListener('keydown', x => { x.stopPropagation(); if (x.key === 'Enter') q.blur(); if (x.key === 'Escape') { q.value = tt(t.n); q.blur(); } });
    };
    // Tıklama çubuğu yeniden çizdiği için 'dblclick' hiç gelmez; ikinci tıklama sayısından anlaşılır
    f.append(h('button', { class: i === app.ws.cur ? 'hot' : '', 'aria-current': i === app.ws.cur ? 'page' : null, 'data-tip': tt`Sekme. Çift tıkla ya da F2: adını değiştir. Alt+${i + 1} açar, Delete kapatır`, onkeydown: e => { if (e.key === 'F2') { e.preventDefault(); rename(e.currentTarget); } else if (e.key === 'Delete') { e.preventDefault(); app.ws.closeTab(i); } }, onclick: e => e.detail > 1 ? rename(e.currentTarget) : i !== app.ws.cur && app.ws.show(i) },
      tt(t.n), i === app.ws.cur && app.ws.tabs.length > 1 ? h('span', { class: 'mute', role: 'button', 'aria-label': tt('Sekmeyi kapat'), onclick: e => { e.stopPropagation(); app.ws.closeTab(i); } }, ' ×') : null));
  });
  f.append(h('button', { 'data-tip': tt('Yeni sekme'), 'aria-label': tt('Yeni sekme'), onclick: () => app.ws.addTab() }, '+'), app.duzen?.button() || '', h('span', { class: 'sp0' }), jb = h('span', { class: 'jb' })); jobs();
  if (at >= 0) { const q = f.querySelectorAll('button'); q[Math.min(at, q.length - 1)]?.focus(); }          // çubuk yeniden çizilince odak düşmesin
}
app.drawTabs = foot;

function alerts() {
  on('alert', a => { toast(a.msg || tt('Alarm'), '', { ms: 15000, click: () => app.exec(a.cmd || (a.sym ? a.sym + ' GP' : 'ALRT')) }); if (app.settings.notify && 'Notification' in window && Notification.permission === 'granted' && document.hidden) new Notification(tt('Terminal alarmı'), { body: a.msg }); });
  on('toast', a => toast(a.msg, a.tone));
  // Program güncellenip yeniden başladı: açık sayfa eski kodla kalmasın. Düzen saklı olduğu için yenilemek ekranı bozmaz; yazı yazılıyorsa beklenir.
  on('yeni', () => { if (/INPUT|TEXTAREA/.test(document.activeElement?.tagName) && document.activeElement.value) toast(tt('Program güncellendi. Sayfayı yenilemek için tıkla.'), '', { ms: 600000, click: () => location.reload() }); else location.reload(); });
}
// Yazdırma görünümü: tek panel, açık renk, kâğıt genişliği. Çalışma alanına dokunmaz. Adrese &bekle eklenirse yazdırma penceresi açılmaz.
async function print(b, st, quiet) {
  const r = document.documentElement; look({ theme: 'acik', colors: b.settings.colors }); r.dataset.print = ''; r.style.removeProperty('--fs');
  app.ws = new Workspace(app, $('#ws')); app.ws.save = app.ws._save = app.ws._hash = () => {}; app.cmd = new Cmd(app); app.exec = () => {};
  try { st = JSON.parse(st); } catch { st = { fn: 'TOP' }; }
  app.ws.restore({ cur: 0, tabs: [{ n: tt('Yazdır'), root: { st: { ...st, l: 0 } } }] });
  const wait = ms => new Promise(f => setTimeout(f, ms)), p = app.ws.active;
  for (let i = 0; i < 300 && (!p.doc || $('.busy') || $('.sk0')); i++) await wait(100);
  app.title(); await document.fonts?.ready; await wait(700);          // grafikler yerleşsin
  await p.cur?.inst?.still?.();
  for (const e of document.querySelectorAll('.tb')) if (e.scrollWidth > e.clientWidth + 2) e.firstElementChild.style.zoom = e.clientWidth / e.scrollWidth;      // kâğıtta kaydırma yok: geniş tablo küçülür
  r.dataset.print = 'hazir'; if (!quiet && !p.doc?.error) window.print();
}
async function boot() {
  let b;
  try { b = await get('boot'); } catch (e) { clear($('#ws')).append(h('div', { class: 'er', style: { margin: 'auto' } }, h('b', null, e.message), e.hint, h('div', null, h('button', { class: 'bt', onclick: () => location.reload() }, tt('Yeniden dene'))))); setTimeout(boot, 4000); return; }
  for (const f of b.fns) { app.fns.set(f.code, f); } for (const f of b.fns) for (const a of f.alias) if (!app.fns.has(up(a))) app.fns.set(up(a), f);
  if (await tani(b.settings)) b = await get('boot').catch(() => b);          // ilk açılış ya da yer değişti: sunucu saatleri ve ülkeyi yeni dilime göre yazar
  app.kinds = b.kinds; app.ad = b.ad; app.applySettings(b.settings); ulkeyle(b.settings.ev); tip.install();
  const u = new URLSearchParams(location.search); if (u.has('yazdir')) return print(b, u.get('yazdir'), u.has('bekle'));
  app.ws = new Workspace(app, $('#ws')); app.cmd = new Cmd(app); app.fav = favorites(app); app.duzen = layouts(app); sekmeGoster(app); const fiyat = () => fiyatSor(app, b.fiyat); app.tur = tur(app, b.tur, fiyat);
  let loc = null; try { loc = JSON.parse(localStorage.getItem('bt.ws')); } catch { /* yok say */ }
  const hash = decodeURIComponent(location.hash.slice(1).replaceAll('+', ' '));
  status(); app.setStatus(b.status);
  const last = loc && (loc.t || 0) >= (b.ws?.t || 0) ? loc : b.ws;
  app.ws.restore(history.state?.ws || (hash ? last : opening(app, last)));          // seçilen açılış ekranı yalnız yeni açılışta gelir; sayfa yenilenince eldeki düzen durur
  const eski = hash && [app.ws.active, ...app.ws.visible()].find(p => app.ws.cmdOf(p) === hash);
  if (eski) app.ws.focus(eski); else if (hash) app.exec(hash, {});
  foot(); app.ribbon = ribbon(app); heads(); alerts(); install(app); autoRefresh(app); connect(); setTimeout(fiyat, 1500);
  addEventListener('popstate', e => { if (e.state?.ws) app.ws.restore(e.state.ws); else if (location.hash) app.exec(decodeURIComponent(location.hash.slice(1).replaceAll('+', ' '))); foot(); });
  $('#brand').addEventListener('click', () => app.exec(app.settings.home || 'TOP'));
  const help = e => { app.cmd.done(''); app.exec('HELP', { split: e.metaKey || e.ctrlKey }); };
  $('#help').addEventListener('click', help);
  addEventListener('keydown', e => {
    if (!e.altKey || e.ctrlKey || e.metaKey || /^Arrow/.test(e.key) && /INPUT|TEXTAREA/.test(e.target.tagName) && e.target.value) return;          // yazarken Alt+ok sözcük atlar
    if (/^Digit[1-9]$/.test(e.code) && app.ws.tabs[+e.code[5] - 1]) { e.preventDefault(); app.ws.show(+e.code[5] - 1); app.ws.active.body.focus({ preventScroll: true }); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); app.ws.active?.step(-1); } else if (e.key === 'ArrowRight') { e.preventDefault(); app.ws.active?.step(1); }
    else if (e.code === 'KeyN') { e.preventDefault(); app.ws.move(1); }
  });
  // F1 rehberi, ? açık ekranın yardımını getirir; yazı yazarken ? harf olarak kalır
  addEventListener('keydown', e => {
    if (e.key === 'F1') { e.preventDefault(); help(e); }
    else if (e.key === '?' && !e.ctrlKey && !e.metaKey && !e.altKey && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) { e.preventDefault(); app.ws.active?.toggleHelp(); }
  });
  addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'p' && app.ws.active) { e.preventDefault(); app.ws.active.print(); } });
}
boot();
