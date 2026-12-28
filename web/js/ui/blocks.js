// Sunucunun döndürdüğü blokları çizer. bk: {open(komut, seçenek), state, panel}. Her bloğun durumu (sıralama, aralık) yenilemede korunur.
import { h, clear, add } from '../core/dom.js';
import * as F from '../core/fmt.js';
import * as C from './charts.js';
import { act, emit, tell, ApiError } from '../core/net.js';
import { toast } from './toast.js';
import { picker } from './sutun.js';
import { dugme as resim } from './resim.js';
import { izli, sonda } from './izle.js';
import { tt } from '../core/dil.js';

const raw = v => v && typeof v === 'object' && !Array.isArray(v) ? v.v : v;
// Bağlantı gerçek bir adres taşır: orta tık yeni tarayıcı sekmesinde, Ctrl/⌘ tık yeni panelde açar.
export const href = cmd => '#' + encodeURIComponent(cmd).replaceAll('%20', '+').replaceAll('%3A', ':');
// İngilizcede düğmede ekranın İngilizce kodu yazar (AYAR → SETTINGS); komut değişmez
const kodlu = (cmd, l) => typeof l !== 'string' ? l : l.replace(/\p{Lu}{2,}/gu, w => { const f = window.bt?.fns.get(w); return f?.kod && f.code === w && cmd.split(' ').includes(w) ? f.kod : w; });
export const link = (bk, cmd, label, cls = 'lnk') => h('a', { class: cls, href: href(cmd), onclick: e => { e.preventDefault(); e.stopPropagation(); bk.open(cmd, { split: e.metaKey || e.ctrlKey }); } }, kodlu(cmd, label));

const CTX = new WeakMap();          // blok → bağlam; alt notundaki komutlar buradan açılır
export function render(b, bk, i) {
  const key = b.id || `${b.t}:${b.title || i}`;
  const st = bk.states[key] ||= {};
  const ctx = { ...bk, state: st }; CTX.set(b, ctx);
  try {
    const f = R[b.t];
    if (!f) throw new Error(tt`Bilinmeyen blok: ${b.t}`);
    return f(b, ctx);
  } catch (e) {
    console.error(e);
    return h('div', { class: 'nt bad' }, tt`${b.title || tt('Bu bölüm')} çizilemedi: ${e.message}`);
  }
}
export const all = (bs, bk) => bs.map((b, i) => render(b, bk, i));

function frame(b, body, tools) {
  const hd = b.title || tools?.length ? h('h3', null, b.title || '', b.sub ? h('small', null, b.sub) : null, h('span', { class: 'sp0' }), tools) : null;
  return h('section', { class: 'bk' }, hd, body, b.note ? h('p', { class: 'bn' }, rich(b.note, CTX.get(b))) : null);
}

// Satır seçme (b.sec): ilk hücreye kutu koyar, tablonun üstüne eylem çubuğu. Çubuğu web/js/panels/<sec.mod>.js'in cubuk(kök, {rows, n, all, data, bk, clear}) işlevi çizer.
// rows(): seçilen satırlar; seçim yoksa görünen sırayla bütün satırlar. Seçim satırın sym'iyle tutulur, yenilemede korunur.
function secici(b, st, bk) {
  const sel = st.sel ||= new Set(), has = new Set(b.rows.map(r => r.sym)), bar = h('div', { class: 'secb' }); for (const k of [...sel]) if (!has.has(k)) sel.delete(k);
  let rs = b.rows, mod = null, boxes = [], top = null;
  const mark = () => { const n = sel.size; for (const [k, x, tr] of boxes) { x.checked = sel.has(k); tr.classList.toggle('secili', x.checked); } if (top) { top.checked = n > 0 && n === has.size; top.indeterminate = n > 0 && n < has.size; }
    mod?.cubuk(bar, { rows: () => sel.size ? rs.filter(r => sel.has(r.sym)) : rs, n, all: rs.length, data: b.sec, bk, clear: () => { sel.clear(); mark(); } }); };
  const kutu = (l, f) => h('input', { type: 'checkbox', class: 'sec', 'aria-label': l, onclick: e => e.stopPropagation(), onchange: f });
  import(`/js/panels/${b.sec.mod}.js`).then(m => { mod = m; mark(); });
  return { bar, mark, satir(r, tr) { const x = kutu(tt`${raw(r.code) ?? r.sym} seç`, e => { e.target.checked ? sel.add(r.sym) : sel.delete(r.sym); mark(); }); boxes.push([r.sym, x, tr]); tr.firstChild.prepend(x); },
    bas(th) { top = kutu(tt('Hepsini seç'), e => { sel.clear(); if (e.target.checked) for (const r of rs) sel.add(r.sym); mark(); }); th.prepend(top); }, yeni() { boxes = []; top = null; }, sira(x) { rs = x; } };
}

// -- tablo --
const HID = new Set(['spark', 'bar']);
function cellBody(v, k, bk, dec, max, iz) {
  const o = v && typeof v === 'object' && !Array.isArray(v) ? v : null, x = o ? o.v : v;
  if (k === 'spark') { const g = Array.isArray(x) ? C.spark(x) : null; if (g && o?.c === 'duz') g.firstChild.setAttribute('stroke', 'var(--ink3)'); return g || (o?.c === 'duz' ? '' : F.NONE); }          // duz: artışı iyi ya da kötü olmayan kalem (borç, gider)
  if (k === 'bar') return x == null ? F.NONE : [h('span', { class: 'hb', style: { width: Math.max(1, Math.abs(x) / (max || 1) * 70) + 'px', background: x < 0 ? 'var(--down)' : null } }), F.num(x, dec ?? 1)];
  const t = o?.t ?? F.f(x, o?.f || k, dec);          // t: sayının yerine yazılan söz ("eksiye geçti"); sıralama ve CSV sayıyla sürer
  if (o?.iz && iz) return izli(o, t, ...iz);          // mali tablo hücresi: çıktığı belgeyi gösteren kartı açar
  if (o?.url) return h('a', { href: o.url, target: '_blank', rel: 'noopener noreferrer' }, t);
  if (o?.cmd) return link(bk, o.cmd, t);
  if (k === 'sym' && x) return link(bk, `${o?.sym || x} DES`, t);
  if (o?.tel) return [h('span', { class: 'nm' }, t), h('span', { class: 'iki' }, o.tel)];          // tel: dar tabloda onun yerine iki satıra yayılan yazım
  return t;
}
// Hesap tablosunun tanıyacağı yazım, seçili dilin ondalığıyla: Türkçede 1234,5 ; 24.12.2026, İngilizcede 1234.5 , 2026-12-24. Bölmeden artan basamaklar atılır.
function csvCell(v, k) {
  k = v?.f || k; v = raw(v); if (v == null || Array.isArray(v)) return '';
  if (k === 'date' || k === 'ym') return v ? F.duz(v) : ''; if (k === 'y') return F.f(v, k); if (k === 'dg') return F.duz(F.tday(v)); if (k === 'dt' && typeof v === 'number') return F.duz(F.tday(v)) + ' ' + F.time(v); if (k === 'time' && typeof v === 'number') return F.time(v);
  if (typeof v === 'number') return (v && Math.abs(v) < 1e-6 ? v.toFixed(12).replace(/0+$/, '') : String(+v.toPrecision(10))).replace('.', F.ondalik);
  v = String(v); if (/^[=+@\t\r-]/.test(v) && !/^[+-]?[\d.,% ]+$/.test(v)) v = "'" + v; return /[;,"\r\n]/.test(v) && (v.includes(AYR) || /["\r\n]/.test(v)) ? '"' + v.replaceAll('"', '""') + '"' : v;      // = + - @ ile başlayan metni hesap tablosu formül sanıp çalıştırmasın
}
const AYR = F.ondalik === ',' ? ';' : ',';
const UNIT = { pct: '%', pc: '%', pp: tt('yüzde puan'), bp: tt('baz puan'), days: tt('gün'), x: tt('kat') };
// fs: sütunların biçimi; verilirse tarih tarih gibi yazılır, başlığa birim eklenir
export function saveCsv(name, head, rows, fs = []) {
  const hd = head.map((t, i) => { const u = UNIT[fs[i]]; return !u || F.fold(t).includes(F.fold(u)) ? t : `${t} (${u})`.trim(); });
  const t = '\ufeff' + [hd.map(x => csvCell(x)), ...rows.map(r => r.map((v, i) => csvCell(v, fs[i])))].map(r => r.join(AYR)).join('\r\n');
  const a = h('a', { href: URL.createObjectURL(new Blob([t], { type: 'text/csv;charset=utf-8' })), download: `${F.fold(name).replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || tt('tablo')}-${F.today()}.csv` });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function table(b, bk) {
  const st = bk.state, pick = picker(b, bk, () => table(b, bk)), cols = pick.cols, base = pick.base, root = C.fits(h('div', { class: 'tb' + (st.full ? ' full' : '') })), lim = b.limit || 150;
  // Dar ekranda gizlenen sütunlar (nm). Kodun yanındaki ad ve hissenin sektörü de öyle: telefonda asıl sayıları ekranın dışına iter. nm: false olan sütun gizlenmez, kısalır (ks).
  const nm = new Set(base.filter((c, i) => c.nm ?? (base.length > 4 && c.f === 'str' && ((c.tl || c.label) === 'Ad' && base[i - 1]?.f === 'sym' || (c.tl || c.label) === 'Sektör' && base.some(q => q.f === 'sym')))).map(c => c.id));
  if (st.sort === undefined && b.sort) st.sort = b.sort;
  const sec = b.sec && b.rows.length ? secici(b, st, bk) : null;
  // Yana kayan tabloda yerinde duran ilk sütun uzun adsa kesilmez, alt satıra iner: telefonda üzerine gelip tamamını okumak yok.
  const uz = cols[0]?.f === 'str' ? Math.max(0, ...b.rows.map(r => String(raw(r[cols[0].id]) ?? '').length)) : 0;
  if (uz > 12) { root.classList.add('uz'); root.style.setProperty('--uz', uz + 'ch'); }
  const heat = {}, maxs = {};
  for (const c of cols) {
    if (!c.heat && c.f !== 'bar') continue;
    const v = b.rows.map(r => raw(r[c.id])).filter(x => typeof x === 'number');
    if (!v.length) continue;
    maxs[c.id] = Math.max(...v.map(Math.abs));
    if (c.heat) { const q = v.map(Math.abs).sort((x, y) => x - y), m = q[Math.floor(q.length * .95)] || 1; heat[c.id] = c.heat === 'seq' ? C.mixer('seq', Math.min(...v), Math.max(...v)) : C.mixer('dir', -m * 1.6, m * 1.6); }
  }
  const body = () => {
    let rs = b.rows;
    if (st.q) { const q = F.fold(st.q); rs = rs.filter(r => base.some(c => { const v = raw(r[c.id]); return v != null && typeof v !== 'object' && F.fold(v).includes(q); })); }
    if (st.sort) { const [id, d] = st.sort, k = v => { v = raw(v); return Array.isArray(v) ? (v.length ? v[v.length - 1] / v[0] : null) : v === '' ? null : v; }; rs = rs.slice().sort((x, y) => { const a = k(x[id]), c = k(y[id]); return a == null || c == null ? F.cmp(a, c) : d * F.cmp(a, c); }); }
    const n = rs.length, cut = !st.all && n > lim ? rs.slice(0, lim) : rs.slice(), out = []; sec?.sira(rs);
    for (const r of b.rows) if (r._pin && !cut.includes(r)) cut.push(r);          // _pin: süzgeç ve satır sınırı ne olursa olsun görünen satır
    let grp;
    for (const r of cut) {
      if (b.group && !st.sort && r[b.group] !== grp) { grp = r[b.group]; out.push(h('tr', { class: 'g' }, h('td', { colspan: cols.length }, grp || tt('Diğer')))); }
      const cmd = r._cmd || (b.cmd && b.cmd.replace(/\{(\w+)\}/g, (_, k) => raw(r[k]) ?? ''));
      const tr = h('tr', { class: [r._s || '', cmd ? 'rc' : ''].join(' ').trim(), onclick: cmd ? e => { if (!getSelection().toString()) bk.open(cmd, { split: e.metaKey || e.ctrlKey }); } : null });
      for (const c of cols) {
        const v = r[c.id], o = v && typeof v === 'object' && !Array.isArray(v) ? v : null, x = raw(v), k = o?.f || (c.f === 'str' || c.f === 'spark' ? null : r._f) || c.f, m = heat[c.id]?.(x);
        const td = h('td', { class: [left(c) ? 'l' : '', o?.c || (m || c.nt ? '' : F.tone(x, k, c.dec)), c.w === 'wide' ? 'w' : '', nm.has(c.id) ? 'nm' : c.nm === false ? 'ks' : ''].join(' ').trim(), 'data-tip': o?.n || null, style: m ? { background: m.bg, color: m.ink } : null });
        tr.append(add(td, [cellBody(v, k, bk, k === 'px' || k === 'chg' ? r._d ?? c.dec : c.dec, maxs[c.id], b.belge && [b, r, c])]));
      }
      if (r._act) tr.lastChild.append(...r._act.flatMap(a => { const q = h('button', { class: a.c || '', onclick: e => { e.stopPropagation(); if (a.ask && !confirmRow(q, a)) return; run(a.do, a.body, bk).catch(() => {}); } }, a.label); if (armed && same(armed.a, a)) wear(q); return [' ', q]; }));
      if (cmd && !tr.querySelector('a,button')) tr.tabIndex = 0;
      sec?.satir(r, tr); out.push(tr);
    }
    return { out, n, shown: Math.min(n, cut.length) };
  };
  const left = c => c.al ? c.al === 'l' : !F.NUMERIC.has(c.f) || c === cols[0] && F.DATES.has(c.f);
  // Yan yana sütunların ortak üst başlığı (top). Dar ekranda gizlenen sütun varsa oradaki genişlikler ayrı satırda tutulur.
  const tops = (cs, k) => {
    if (!cs.some(c => c.top)) return null;
    const g = []; for (const c of cs) { const p = g[g.length - 1]; if (p && c.top && p[0] === c.top) p[1]++; else g.push([c.top || '', 1]); }
    return h('tr', { class: ('hg ' + (nm.size ? k || 'gen' : '')).trim() }, g.map(([t, n]) => h('th', { class: t ? '' : 'bos', colspan: n > 1 ? n : null, scope: t ? 'colgroup' : null }, t)));
  };
  // Klavye: Enter satırı açar, yukarı aşağı oklar satırlar arasında gezer
  const keys = e => {
    const tr = e.target.closest('tr'); if (e.key === 'Enter' && e.target === tr) { e.preventDefault(); tr.click(); return; }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' || !tr || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    let q = tr; do q = e.key === 'ArrowDown' ? q.nextElementSibling : q.previousElementSibling; while (q && !q.matches('[tabindex]') && !q.querySelector('a,button'));
    if (q) { e.preventDefault(); (q.matches('[tabindex]') ? q : q.querySelector('a,button')).focus(); }
  };
  const draw = foc => {
    sec?.yeni(); const { out, n, shown } = body();
    clear(root);
    if (!b.rows.length) { root.append(h('div', { class: 'er' }, rich(b.empty || tt('Kayıt yok'), bk))); return; }
    root.append(h('table', { class: b.dense ? 'dense' : '' },
      h('thead', null, tops(cols, ''), nm.size ? tops(cols.filter(c => !nm.has(c.id)), 'dar') : null, h('tr', null, cols.map(c => { const o = st.sort?.[0] === c.id ? st.sort[1] : 0; const sort = () => { if (b.nosort) return; st.sort = !o ? [c.id, left(c) ? 1 : -1] : o === (left(c) ? 1 : -1) ? [c.id, -o] : null; draw(c.id); };
        return h('th', { class: [left(c) ? 'l' : '', nm.has(c.id) ? 'nm' : '', b.nosort ? 'ns' : ''].join(' ').trim(), scope: 'col', 'data-c': c.id, tabindex: b.nosort ? (c.tip ? 0 : null) : 0, 'data-tip': c.tip || null, 'aria-sort': o ? (o > 0 ? 'ascending' : 'descending') : 'none', onclick: sort, onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sort(); } } }, c.label); }))),
      h('tbody', { onkeydown: keys }, out.length ? out : h('tr', null, h('td', { class: 'l mute', colspan: cols.length }, tt('Eşleşen satır yok')))),
      b.foot ? h('tfoot', null, h('tr', null, cols.map(c => { const v = b.foot[c.id]; return add(h('td', { class: [left(c) ? 'l' : '', c.nt ? '' : F.tone(raw(v), c.f, c.dec), nm.has(c.id) ? 'nm' : ''].join(' ') }), [v == null ? '' : typeof v === 'string' ? v : cellBody(v, c.f, bk, c.dec, maxs[c.id])]); }))) : null));
    if (n > shown) root.append(h('button', { class: 'more', onclick: () => { st.all = true; draw(); } }, tt`Tümünü göster (${F.num(n, 0)} satır)`));
    if (cnt) cnt.textContent = tt`${F.num(n, 0)} satır`;
    if (sec) { sec.bas(root.querySelector('thead tr:last-child th')); sec.mark(); }
    C.sigdir(root); if (foc) [...root.querySelectorAll('th')].find(x => x.dataset.c === foc)?.focus();
  };
  const tools = []; let cnt = null;
  if (b.search ?? b.rows.length > 40) { cnt = h('small'); tools.push(cnt, h('input', { class: 'in', placeholder: tt('Süz'), value: st.q || '', 'aria-label': tt('Tabloyu süz'), style: { width: '120px' }, oninput: e => { st.q = e.target.value; st.all = false; draw(); } })); }
  if (nm.size && b.rows.length) tools.push(h('button', { class: 'nmb', onclick: e => { st.full = !st.full; root.classList.toggle('full', st.full); e.target.textContent = st.full ? tt('Az sütun') : tt('Bütün sütunlar'); C.sigdir(root); } }, st.full ? tt('Az sütun') : tt('Bütün sütunlar')));
  const send = cs => { cs = cs.filter(c => (!HID.has(c.f) || c.f === 'bar') && c.csv !== false); saveCsv(b.title || bk.panel?.fn || tt('tablo'), cs.map(c => (c.top ? c.top + ', ' : '') + c.label), b.rows.map(r => cs.map(c => r[c.id])), cs.map(c => c.f)); };
  if (b.rows.length && b.csv !== false) tools.push(pick.button, h('button', { 'data-tip': tt('Tabloyu CSV olarak indir'), onclick: e => pick.csv ? pick.csv(e.currentTarget, send) : send(cols) }, 'CSV'));
  draw(); if (b.son) sonda(root, st);
  const el = frame(b, sec ? [sec.bar, root] : root, tools); return pick.watch ? pick.watch(el) : el;
}
// Silme gibi geri dönüşü olmayan işlem iki tıklama ister. Soru düğmeye değil kayda bağlıdır: arada gelen veri tabloyu yeniden çizse de sorulmuş kalır.
let armed = null;
const same = (a, b) => a.do === b.do && JSON.stringify(a.body ?? null) === JSON.stringify(b.body ?? null);
const wear = q => { q.textContent = armed.a.ask; q.classList.add('down'); armed.els.push(q); };
const disarm = () => { if (!armed) return; const { a, els, t } = armed; clearTimeout(t); armed = null; for (const q of els) { q.textContent = a.label; q.classList.remove('down'); } };
function confirmRow(q, a) { const yes = armed && same(armed.a, a); disarm(); if (yes) return true; armed = { a, els: [], t: setTimeout(disarm, 3000) }; wear(q); return false; }
export async function run(name, body, bk) {
  try {
    const r = await act(name, body);
    if (r.msg) toast(r.msg, 'good');
    if (r.open) bk.open(r.open);
    emit('user', { action: name });
    return r;
  } catch (e) { toast(tell(e), 'bad'); throw e; }
}

// -- ötekiler --
const pdec = b => k => k === 'px' || k === 'chg' ? b.dec : undefined;          // kur dört, won sıfır basamak: başlıktaki fiyatla aynı yazılır
function kv(b, bk) {
  const dec = pdec(b);
  return frame(b, h('dl', { class: 'kv', style: { '--c': b.cols, margin: 0 } }, b.items.map(q => h('div', null, h('dt', { 'data-tip': q.n || null }, q.k),
    h('dd', { class: (q.c || F.tone(raw(q.v), q.f) || '') + (q.f && q.f !== 'str' ? ' nw' : '') }, q.cmd ? link(bk, q.cmd, F.f(raw(q.v), q.f, dec(q.f))) : cellBody(q.v, q.f, bk, dec(q.f)))))));
}
function tiles(b, bk) {
  const dec = pdec(b);
  return h('section', { class: 'bk' }, b.title ? h('h3', null, b.title) : null, h('div', { class: 'tl' }, b.items.map(q => h(q.cmd ? 'button' : 'div', { class: q.cmd ? 'tl-b' : '', 'data-tip': [q.v?.n, q.n].filter(Boolean).join('. ') || null, onclick: q.cmd ? () => bk.open(q.cmd) : null },
    h('span', null, q.k), h('b', { class: (F.tone(raw(q.v), q.f) || '') + (typeof raw(q.v) === 'string' ? ' tx' : '') }, (q.v?.yak ? '~' : '') + F.f(raw(q.v), q.f, dec(q.f))), q.s != null ? h('small', { class: q.s.c || F.tone(raw(q.s), q.sf) || 'mute' }, q.s.t ?? F.f(raw(q.s), q.sf)) : null))), b.note ? h('p', { class: 'bn' }, rich(b.note, bk)) : null);
}
function chart(draw, data) {
  return (b, bk) => {
    const box = h('div'), st = bk.state;
    const paint = () => { clear(box).append(st.tab ? table({ ...data(b), csv: false, search: false }, { ...bk, state: (st.t ||= {}) }) : draw(b, bk)); };
    const tools = [h('button', { 'aria-pressed': 'false', onclick: e => { st.tab = !st.tab; e.target.textContent = st.tab ? tt('Grafik') : tt('Tablo'); paint(); } }, st.tab ? tt('Grafik') : tt('Tablo')),
      h('button', { 'data-tip': tt('Grafiğin verisini CSV olarak indir'), onclick: () => { const t = data(b); saveCsv(b.title || tt('grafik'), t.cols.map(c => c.label), t.rows.map(r => t.cols.map(c => r[c.id])), t.cols.map(c => c.f)); } }, 'CSV'),
      resim(b, bk, (q, x, boy) => draw({ ...q, h: boy, fill: false }, x), { dogal: b.t === 'bars' && b.horiz })];
    paint();
    return frame(b, box, tools);
  };
}
const lineData = b => { const m = new Map(); b.series.forEach((q, i) => q.d.forEach((d, j) => { if (!m.has(d)) m.set(d, { d }); m.get(d)['s' + i] = q.v[j]; })); return { cols: [{ id: 'd', label: tt('Tarih'), f: b.xf || 'date', al: 'l' }, ...b.series.map((q, i) => ({ id: 's' + i, label: q.name, f: q.f && q.f !== 'm' ? q.f : b.f || 'n2', dec: b.dec }))], rows: [...m.values()].sort((x, y) => y.d - x.d), limit: 60 }; };
const barData = b => ({ cols: [{ id: 'c', label: b.catl || '', f: 'str' }, ...b.series.map((q, i) => ({ id: 's' + i, label: q.name, f: q.f || b.f || 'n2' }))], rows: b.cats.map((c, i) => Object.assign({ c }, ...b.series.map((q, j) => ({ ['s' + j]: q.v[i] })))) });
const scData = b => ({ cols: [{ id: 'l', label: tt('Ad'), f: 'str' }, { id: 'n', label: '', f: 'str' }, { id: 'x', label: b.x.label, f: b.x.f }, { id: 'y', label: b.y.label, f: b.y.f }], rows: b.pts });
const treeData = b => ({ cols: [{ id: 'l', label: tt('Kod'), f: 'sym' }, { id: 'n', label: tt('Ad'), f: 'str' }, { id: 'g', label: tt('Grup'), f: 'str' }, { id: 'w', label: b.wl || tt('Piyasa değeri'), f: 'big' }, { id: 'c', label: b.cl || tt('Değişim'), f: b.f || 'pct' }], rows: b.items, sort: ['w', -1] });

function items(b, bk) {
  const st = bk.state, n = st.all ? b.items.length : Math.min(b.limit || 60, b.items.length), box = h('div');
  if (!b.items.length) return frame(b, h('div', { class: 'er' }, rich(b.empty || tt('Kayıt yok'), bk)));
  let day;
  for (const q of b.items.slice(0, n)) {
    const d = q.ts ? F.tday(q.ts) : q.d;
    if (b.days !== false && d && d !== day) { day = d; box.append(h('div', { class: 'mute', style: { 'padding-top': '6px' } }, d === F.today() ? tt('Bugün') : F.dayLong(d))); }
    box.append(h('div', { class: 'it' }, h('time', null, q.ts ? F.time(q.ts) : ''), h('div', null,
      q.sym ? [(Array.isArray(q.sym) ? q.sym : [q.sym]).slice(0, 6).map(x => [link(bk, x + ' DES', x), ' '])] : null,
      q.url ? h('a', { class: 'ti', href: q.url, target: '_blank', rel: 'noopener noreferrer' }, q.title) : q.cmd ? link(bk, q.cmd, q.title, 'ti') : h('span', { class: q.c || '' }, q.title),
      q.tag && q.tag !== q.title || q.src ? h('span', { class: 'tg' }, ' ', [q.tag === q.title ? '' : q.tag, q.src].filter(Boolean).join(' · ')) : null,
      q.text ? h('p', null, q.text) : null)));
  }
  if (n < b.items.length) box.append(h('button', { class: 'more', onclick: e => { st.all = true; const p = e.target.closest('.bk'); p.replaceWith(items(b, bk)); } }, tt`Tümünü göster (${b.items.length})`));
  return frame(b, box);
}
export const en = w => w / 12 + 'em';          // kutunun eni 12 piksellik yazıya göredir: yazı büyüyünce (ayarlardan, telefonda) örnek metin kesilmesin
export function field(q, vals = {}) {
  const v = vals[q.id] ?? q.value ?? '', a = { class: 'in', name: q.id, 'aria-label': q.label, placeholder: q.hint || null, autocomplete: 'off', style: { width: q.w ? en(q.w) : null } };
  let e;
  if (q.type === 'select') e = h('select', a, q.options.map(o => { const [x, l] = Array.isArray(o) ? o : [o, o]; return h('option', { value: x, selected: String(x) === String(v) }, l); }));
  else if (q.type === 'area') e = h('textarea', { ...a, rows: q.rows || 5 }, v);
  else if (q.type === 'check') return h('label', { class: 'ck' }, h('input', { type: 'checkbox', name: q.id, checked: !!v }), q.label);
  else if (q.type === 'date') e = h('input', { ...a, type: 'date', value: v ? (String(v).includes('-') ? v : String(v).replace(/^(\d{4})(\d\d)(\d\d)$/, '$1-$2-$3')) : '' });
  else e = h('input', { ...a, type: q.type === 'pass' ? 'password' : 'text', inputmode: q.type === 'num' ? 'decimal' : null, value: q.type === 'num' && typeof v === 'number' ? F.plain(v) : v, 'data-sym': q.type === 'sym' ? 1 : null, spellcheck: 'false' });
  return h('label', { style: q.type === 'area' ? { flex: '1 1 100%' } : {} }, q.label, e, q.help ? h('small', null, q.help) : null);
}
// keep: gizli alan, form ilk değiştiği andaki değerini korur. Ekran yenilense de kaydın hangi hâline yazıldığı belli kalır.
// git: sunucuya giden hâli; sayı kutusundaki yazı dilin ondalığından sunucununkine çevrilir
export function values(fm, fields, old, git) {
  const o = {};
  for (const q of fields) { const e = fm.elements[q.id]; if (!e) { if (q.type === 'hidden') o[q.id] = q.keep && old && q.id in old ? old[q.id] : q.value; continue; } o[q.id] = q.type === 'check' ? e.checked : q.type === 'date' ? (e.value ? +e.value.replaceAll('-', '') : null) : git && q.type === 'num' ? F.yolla(e.value) : e.value.trim(); }
  return o;
}
function form(b, bk) {
  const st = bk.state, err = h('div', { class: 'fe', role: 'alert', hidden: true });
  const fm = h('form', { class: 'fm', onsubmit: async e => {
    e.preventDefault(); err.hidden = true; const btn = fm.querySelector('[type=submit]'); btn.disabled = true;
    try { const r = await act(b.action, values(fm, b.fields, st.v, true)); st.v = null; if (r.msg) toast(r.msg, 'good'); if (r.open) bk.open(r.open); emit('user', { action: b.action }); }
    catch (x) { err.textContent = tell(x); err.hidden = false; }
    btn.disabled = false; if (document.activeElement === document.body) btn.focus({ preventScroll: true });          // kapatılan düğme odağı düşürür
  }, oninput: () => { st.v = values(fm, b.fields, st.v); } }, b.fields.filter(q => q.type !== 'hidden').map(q => field(q, st.v || {})), h('button', { class: b.quiet ? 'bt' : 'bt go', type: 'submit', disabled: !!b.off }, b.submit), err);
  return frame(b, fm);
}
// Metnin içindeki komutlar tıklanır: "Ayrıntısı `SEKT` ekranında", görünen ad başkaysa "`OLAY t=bilanco|OLAY bilanço`" ya da parça listesi: ["Ayrıntısı ", {cmd, l}, …]
export const rich = (t, bk) => Array.isArray(t) ? t.map(x => x?.cmd ? link(bk, x.cmd, x.l || x.cmd) : x?.url ? h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, x.l || x.url) : x) : typeof t === 'string' && t.includes('`') ? t.split('`').map((x, i) => { const [c, l] = x.split('|'); return !(i % 2) ? F.bitis(x) : c.startsWith('https://www.sec.gov/') ? h('a', { href: c, target: '_blank', rel: 'noopener noreferrer' }, l || c) : bk ? link(bk, c, l || c) : l || c; }) : typeof t === 'string' ? F.bitis(t) : t;
const TUS = /Mac|iPhone|iPad/.test(navigator.platform) ? { Ctrl: '⌘', Alt: 'option' } : {};
const keys = t => t.split(/( · | … )/).map((x, i) => i % 2 ? x : x.split('+').map((k, j) => [j ? '+' : '', h('kbd', null, TUS[k] || k)]));
// Açıklama listesi: ad, komut, metin. Sırayı ve genişliği look seçer (app.css .df)
function defs(b, bk) {
  return frame(b, h('div', { class: 'df ' + (b.look || 'def') }, b.items.map(q => h(q.k || q.cmd ? 'div' : 'p', null,
    q.k ? h('b', { class: q.c || null }, q.kb ? keys(q.k) : q.to ? link(bk, q.to, q.k) : q.k) : null, q.cmd ? link(bk, q.cmd, q.l || q.cmd, 'km') : null, q.v ? h('span', null, rich(q.v, bk)) : null))));
}
const heatData = b => ({ cols: [{ id: 'r', label: '', f: 'str' }, ...b.cols.map((c, i) => ({ id: 'c' + i, label: String(raw(c)), f: b.f }))], rows: b.rows.map((r, i) => Object.assign({ r: raw(r) }, ...b.v[i].map((x, j) => ({ ['c' + j]: x })))) });

const R = {
  table, kv, tiles, items, form, defs,
  line: chart(C.line, lineData), bars: chart(C.bars, barData), scatter: chart(C.scatter, scData), tree: chart(C.tree, treeData),
  heat: (b, bk) => frame(b, C.heat(b, bk), [h('button', { onclick: () => { const t = heatData(b); saveCsv(b.title, t.cols.map(c => c.label), t.rows.map(r => t.cols.map(c => r[c.id])), t.cols.map(c => c.f)); } }, 'CSV'), resim(b, bk, (q, x) => C.heat(q, x), { dogal: true })]),
  // act: satırı kapatan düğme {do, label}
  note: (b, bk) => h('div', { class: 'nt ' + (b.tone || '') + (b.act ? ' cl0' : '') }, b.title ? h('b', null, b.title + ' ') : null, rich(b.text, bk),
    b.act ? h('button', { 'aria-label': b.act.label, 'data-tip': b.act.label, onclick: () => run(b.act.do, b.act.body || {}, bk).then(() => bk.panel?.load()).catch(() => {}) }, '×') : null),
  text: (b, bk) => {
    const t = F.bitis(b.body), st = bk.state, box = h('div', { class: 'tx', lang: b.lang || null }), n = b.cut && t.length > 1.3 * b.cut ? t.lastIndexOf(' ', b.cut) : 0;
    const draw = () => { clear(box).append(n && !st.all ? t.slice(0, n) + ' …' : t); if (n) box.append(h('button', { class: 'more', 'aria-expanded': String(!!st.all), onclick: () => { st.all = !st.all; draw(); box.querySelector('.more').focus(); } }, st.all ? tt('Kısalt') : tt('Devamını göster'))); };
    draw(); return frame(b, box);
  },
  row: (b, bk) => { const n = b.blocks.length; return h('div', { class: 'rw', style: { '--gc': (b.w || Array(n).fill(1)).map(x => `minmax(0,${x}fr)`).join(' ') } }, b.blocks.map((q, i) => h('div', { style: { 'min-width': 0 } }, render(q, bk, i)))); },
  stack: (b, bk) => h('div', null, all(b.blocks, bk)),
  // Öteki blokların arasındaki özel parça; panel kapanınca ya da yenilenince destroy çağrılır.
  custom: (b, bk) => {
    const box = h('section', { class: 'bk' });
    import(`/js/panels/${b.mod}.js`).then(m => {
      const x = m.mount(box, b.data, { ...bk, doc: bk.panel?.doc }), hd = box.querySelector(':scope>h3'); if (x && bk.panel) bk.panel.mods.push(x);
      // Kendi grafiğini çizen parçanın resmi: aynı parça ekran dışında yeniden kurulur
      if (hd && box.querySelector('.ch,.hm')) hd.append(resim({ t: b.mod, title: b.data.title, sub: b.data.sub, note: b.data.note, gizli: b.data.gizli, data: b.data }, bk, (q, y, boy) => { const k = h('div'); m.mount(k, { ...(q.data || b.data), h: boy }, y); for (const e of k.querySelectorAll(':scope>h3,:scope>.bn')) e.remove(); return k; }, { dogal: b.mod === 'riskler' || !!box.querySelector('.hm') }));
    })
      .catch(e => { console.error(e); box.append(h('div', { class: 'nt bad' }, tt`Bu bölüm yüklenemedi: ${e.message}`)); });
    return box;
  },
};
export { ApiError };
