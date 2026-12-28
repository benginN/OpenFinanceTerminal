// GP ve GIP ekranı. Mum ve çizgiler TradingView Lightweight Charts ile çizilir (Apache 2.0, bkz. NOTICE).
import { h, s, clear, css, debounce } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act } from '../core/net.js';
import { toast } from '../ui/toast.js';
import { menu, close as closeMenu } from '../ui/menu.js';
import * as O from '../ui/olcer.js';
import * as E from '../ui/olay.js';
import * as tip from '../ui/tip.js';
import { dugme as resimDugmesi } from '../ui/resim.js';
import * as L from '/vendor/lightweight-charts.js';
import { tt } from '../core/dil.js';

const RG = [['1A', 31, tt('1A')], ['3A', 92, tt('3A')], ['6A', 183, tt('6A')], ['1Y', 366, tt('1Y')], ['3Y', 1096, tt('3Y')], ['5Y', 1827, tt('5Y')], [tt('Tümü'), 0]];
const DONEM = { '1A': tt('1 ay'), '3A': tt('3 ay'), '6A': tt('6 ay'), '1Y': tt('1 yıl'), '3Y': tt('3 yıl'), '5Y': tt('5 yıl') };
const TOOLS = [['', tt('İmleç'), 'M4 2l8 6-4 1-2 4z'], ['trend', tt('Eğilim çizgisi'), 'M3 13L13 3'], ['yatay', tt('Yatay çizgi'), 'M2 8h12'], ['fib', tt('Fibonacci'), 'M2 3h12M2 6.5h12M2 9h12M2 13h12'], ['olc', tt('Ölç: iki gün arasını sürükle. Shift’e basılı tutarak da ölçülür'), 'M8 2v12M5 5l3-3 3 3M5 11l3 3 3-3']];
const COP = 'M3 4.5h10M6 4.5V3h4v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5';
const HARF = [tt('Açılış'), tt('Yüksek'), tt('Düşük'), tt('Kapanış')].map(t => t[0]);
const DIS = { pre: tt('Seans öncesi'), post: tt('Kapanış sonrası') };
const DUZ = { split: tt('bölünme düzeltilmiş'), all: tt('temettü dahil'), none: tt('ham fiyat') };
const FIB = [0, .236, .382, .5, .618, .786, 1];
const svg = d => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 16 16'); const p = document.createElementNS(s.namespaceURI, 'path'); p.setAttribute('d', d); s.append(p); return s; };
const iso = n => { const [y, m, d] = F.ymd(n); return { year: y, month: m, day: d }; };
const vcol = c => css(c) || c;

// Çizimler grafiğin kendi yeniden çizim döngüsüne bağlanır; kaydırma ve yakınlaştırmada kaymaz.
class Drawings {
  constructor(o) { this.o = o; this.items = []; this.tmp = null; this.lines = []; }
  attached(p) { this.p = p; } detached() { this.p = null; }
  update() { this.p?.requestUpdate(); }
  updateAllViews() {}
  paneViews() { const me = this, kat = (z, f) => ({ zOrder: () => z, renderer: () => ({ draw: t => t.useMediaCoordinateSpace(s => me[f](s.context, s.mediaSize)) }) }); return [kat('bottom', 'golge'), kat('top', 'paint')]; }
  // Seans dışındaki mumların arkası; kapanış sonrasıyla ertesi günün seans öncesi arasında ince bir boşluk kalır
  golge(c, sz) {
    const S = this.ses; if (!S) return; const ts = this.p.chart.timeScale(), r = ts.getVisibleLogicalRange(), y = ts.options().barSpacing / 2; if (!r) return;
    c.globalAlpha = .07; c.fillStyle = css('--ink');
    for (let i = Math.max(0, Math.floor(r.from)), n = Math.min(S.length - 1, Math.ceil(r.to)); i <= n; i++) { if (!S[i]) continue; const a = i; while (i < n && S[i + 1] === S[i]) i++; const x0 = ts.logicalToCoordinate(a), x1 = ts.logicalToCoordinate(i); if (x0 != null && x1 != null) c.fillRect(x0 - y, 0, x1 - x0 + 2 * y - (S[i + 1] ? 2 : 0), sz.height); }
    c.globalAlpha = 1;
  }
  // Yüzde ekseninde kitaplık her seriyi kendi ilk değerine göre çevirir: ortalama fiyatın altında ya da üstünde yanlış yerde durur. Göstergeler orada fiyatın ölçeğiyle buradan çizilir.
  each(q, a, z, f) { for (let i = Math.max(0, Math.floor(a)), n = Math.min(q.v.length - 1, Math.ceil(z)); i <= n; i++) if (q.v[i] != null) f(q.v[i], i); }
  autoscaleInfo(a, z) { let lo = Infinity, hi = -Infinity; for (const q of this.lines) this.each(q, a, z, v => { lo = Math.min(lo, v); hi = Math.max(hi, v); }); return hi > lo ? { priceRange: { minValue: lo, maxValue: hi } } : null; }
  overlay(c) {
    const ts = this.p.chart.timeScale(), r = ts.getVisibleLogicalRange(); if (!r) return;
    for (const q of this.lines) {
      c.strokeStyle = c.fillStyle = q.c; c.setLineDash(q.dash ? [3, 3] : []); c.beginPath(); let on = false, son = 0;
      this.each(q, r.from - 1, r.to + 1, (v, i) => { if (q.kopuk && i - son > 1) on = false; son = i; const x = ts.logicalToCoordinate(i), y = this.p.series.priceToCoordinate(v); if (x == null || y == null) return; if (q.dots) { c.moveTo(x + 1.9, y); c.arc(x, y, 1.9, 0, 7); } else { c[on ? 'lineTo' : 'moveTo'](x, y); on = true; } });
      c[q.dots ? 'fill' : 'stroke']();
    }
    c.setLineDash([]);
  }
  xy(q) { const x = this.p.chart.timeScale().logicalToCoordinate(this.o.index(q.d)), y = this.p.series.priceToCoordinate(q.p); return x == null || y == null ? null : [x, y]; }
  paint(c, sz) {
    const k = this.o.k || 1; c.font = 11 * k + 'px ' + css('--mono').split(',')[0]; c.lineWidth = 1.5 * k; this.overlay(c);
    for (const it of [...this.items, this.tmp].filter(Boolean)) {
      const hot = it === this.o.sel, a = this.xy(it.a), b = it.b && this.xy(it.b); if (!a) continue;
      c.strokeStyle = c.fillStyle = hot ? css('--accent') : css('--ink2'); c.setLineDash([]);
      if (it.t === 'yatay') { line(c, 0, a[1], sz.width, a[1]); c.fillText(F.px(it.a.p, this.o.dec), 6 * k, a[1] - 4 * k); }
      else if (b && it.t === 'trend') { line(c, a[0], a[1], b[0], b[1]); if (hot) { dot(c, a); dot(c, b); } }
      else if (b && it.t === 'fib') { const x0 = Math.min(a[0], b[0]), x1 = Math.max(a[0], b[0], x0 + 60 * k); for (const f of FIB) { const p = it.b.p + (it.a.p - it.b.p) * f, y = this.p.series.priceToCoordinate(p); if (y == null) continue; line(c, x0, y, x1, y); c.fillText(`${F.num(f * 100, 1)}  ${F.px(p, this.o.dec)}`, x1 + 4 * k, y + 4 * k); } c.setLineDash([3, 3]); line(c, a[0], a[1], b[0], b[1]); }
      else if (b && it.t === 'olc') this.olc(c, sz, it, a, b);
    }
  }
  // Bütün grafiklerdeki ölçünün aynısı (charts.js olc): aralık gölgelenir, tarih, değişim ve süre altında yazar
  olc(c, sz, it, a, b) {
    const k = this.o.k || 1, x0 = Math.min(a[0], b[0]), x1 = Math.max(a[0], b[0]), ink = css('--ink'), sat = this.o.olc(it); if (x1 - x0 < 1) return;
    c.globalAlpha = .09; c.fillStyle = ink; c.fillRect(x0, 0, x1 - x0, sz.height); c.globalAlpha = 1; c.lineWidth = k; c.strokeStyle = css('--ink3'); for (const x of [x0, x1]) line(c, x, 0, x, sz.height);
    c.fillStyle = css('--s1'); for (const p of [a, b]) dot(c, p, k);
    const ek = q => c.measureText(q.map(p => p[0]).join('')).width, w = Math.min(sz.width - 8 * k, Math.max(...sat.map(ek)) + 14 * k), hh = (sat.length * 15 + 6) * k, x = Math.max(4 * k, Math.min(sz.width - w - 4 * k, (x0 + x1 - w) / 2)), y = sz.height - hh - 30 * k;
    c.fillStyle = css('--raise2'); c.fillRect(x, y, w, hh); c.strokeStyle = css('--line2'); c.strokeRect(x + .5, y + .5, w - 1, hh - 1);
    sat.forEach((q, n) => { let l = x + 7 * k; for (const [t, renk] of q) { c.fillStyle = renk; c.fillText(t, l, y + (14 + n * 15) * k); l += c.measureText(t).width; } });
  }
  near(x, y) { let best = null, m = 7; for (const it of this.items) { const a = this.xy(it.a), b = it.b && this.xy(it.b); if (!a) continue; const d = it.t === 'yatay' ? Math.abs(a[1] - y) : b ? seg(x, y, a, b) : 99; if (d < m) { m = d; best = it; } } return best; }
}
const kare = () => new Promise(r => requestAnimationFrame(r));
const line = (c, x1, y1, x2, y2) => { c.beginPath(); c.moveTo(x1, y1); c.lineTo(x2, y2); c.stroke(); };
const dot = (c, p, k = 1) => { c.beginPath(); c.arc(p[0], p[1], 3.5 * k, 0, 7); c.fill(); };
const seg = (x, y, a, b) => { const dx = b[0] - a[0], dy = b[1] - a[1], t = Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy || 1))); return Math.hypot(x - a[0] - t * dx, y - a[1] - t * dy); };

// bk.resim {k, lr, free, tmp}: resim için ekran dışında, k kat büyük kurulan ikinci grafik; araçları yoktur, görünen aralığı ve ölçüsü öbüründen gelir
export function mount(root, data, bk) {
  const st = bk.states.gp ||= { range: null, log: false, pct: false, tool: '' }, RS = bk.resim, k = RS?.k || 1;
  let D = data, chart, main, series = [], prim, off = [], pend = null, sel = null, free = false, imlec = null;      // free: kullanıcı kaydırdı ya da yakınlaştırdı
  const bar = h('div', { class: 'pc gpb' }), box = h('div', { style: { flex: '1', 'min-height': '0', position: 'relative' } }), leg = h('div', { class: 'gpl' }), host = h('div', { role: 'img', style: { position: 'absolute', inset: '0' } }), olay = s('svg', { class: 'gpo ch', height: 28 });
  box.append(host, olay, leg); root.append(...(RS ? [box] : [bar, box]));
  // Saatler geri alınırken aynı saat iki kez yaşanır; eksen geriye gidemediği için o pencerede tek fark, son anınki kullanılır
  const tek = new WeakMap(), kay = d => { if (!tek.has(d)) tek.set(d, d.some((x, i) => i && x + F.fark(x) <= d[i - 1] + F.fark(d[i - 1])) ? F.fark(d.at(-1)) : null); return tek.get(d); };
  const P = bk.panel, setInd = t => P.setParam('ind', t), T = x => D.intra ? x + (kay(D.d) ?? F.fark(x)) : iso(x);          // panel GP'den GIP'e geçince aynı çizer günlük veriden dakikalığa geçer
  const X = () => D.intra ? D.d : D.d;
  const before = i => { while (--i >= 0 && D.c[i] == null); return D.c[i]; };                 // öğle arasında fiyat boştur
  const yerel = t => { let z = null; for (const x of D.tz || []) if (x[0] <= t) z = x; return z && z[1] !== F.fark(t) ? ' · ' + tt`yerel ${new Date((t + z[1]) * 1000).toISOString().slice(11, 16)}` : ''; };
  const index = d => { const a = D.d; let l = 0, r = a.length; while (l < r) { const m = l + r >> 1; a[m] < d ? l = m + 1 : r = m; } return l; };

  function toolbar() {
    clear(bar); host.style.touchAction = st.tool === 'olc' ? 'none' : '';          // cetvel seçiliyken parmak ölçer, tarayıcı araya girmez
    const seg = h('span', { class: 'seg' }); if (!D.intra) for (const [l, n, ad] of RG) seg.append(h('button', { 'aria-pressed': String(st.rn === l), onclick: () => { st.rn = l; free = false; range(n); toolbar(); legend(null); } }, ad || l));
    const tg = (l, k, t) => h('button', { 'aria-pressed': String(!!st[k]), 'data-tip': t, onclick: () => { st[k] = !st[k]; if (k === 'log' && st.log) st.pct = false; if (k === 'pct' && st.pct) st.log = false; scale(); toolbar(); } }, l);
    bar.append(D.intra ? '' : seg, h('span', { class: 'seg' }, tg(tt('Log'), 'log', tt('Logaritmik eksen')), tg('%', 'pct', tt('Görünen aralığın başına göre yüzde değişim'))),
      h('button', { class: 'bt', onclick: e => indMenu(e.currentTarget) }, tt('Göstergeler')),
      ...D.ind.map(i => h('span', { class: 'chip' }, h('button', { 'data-tip': `${i.name} · ${tt('Parametreyi değiştir')}`, onclick: e => edit(e.currentTarget, i) }, (i.name.match(/\(([A-Z]+)\)/)?.[1] || i.name) + (i.p.length ? ' ' + i.p.join(',') : '')), h('button', { 'aria-label': tt('Kaldır'), onclick: () => setInd(D.ind.filter(x => x !== i).map(x => x.id).join(',')) }, '×'))));
    if (!D.intra) { const inp = h('input', { class: 'in', placeholder: tt`Karşılaştır: ${D.bench && D.bench.s !== 'XU100' ? D.bench.s + ', QQQ' : 'XU100, GARAN'}`, value: D.ctext || '', style: { width: '190px' }, 'aria-label': tt('Karşılaştırılacak semboller') }); inp.addEventListener('keydown', e => { if (e.key === 'Enter') P.setParam('cmp', inp.value.trim().toUpperCase()); }); inp.addEventListener('change', () => { if (inp.value.trim().toUpperCase() !== (D.ctext || '')) P.setParam('cmp', inp.value.trim().toUpperCase()); }); 
      const has = (D.ctext || '').split(/[,;]\s*/).filter(Boolean), b = D.bench, on = b && has.includes(b.s);
      if (b) bar.append(h('span', { class: 'seg' }, h('button', { 'aria-pressed': String(on), 'data-tip': on ? tt`${b.n} karşılaştırmasını kaldır` : tt`${b.n} ile aynı eksende, yüzde olarak karşılaştır`, onclick: () => P.setParam('cmp', (on ? has.filter(x => x !== b.s) : [...has, b.s]).join(',')) }, (on ? '' : '+ ') + b.n)));
      bar.append(inp); }
    if (D.candraw) { const t = h('span', { class: 'seg tools' }); for (const [k, l, d] of TOOLS) t.append(h('button', { 'aria-pressed': String((st.tool || '') === k), 'data-tip': l, 'aria-label': l, onclick: () => { st.tool = k; pend = null; prim.tmp = null; toolbar(); } }, svg(d))); bar.append(t); const ad = sel ? tt('Seçileni sil') : tt('Çizimleri sil'); t.append(h('button', { class: 'cop', disabled: !D.draw.length, 'data-tip': ad, 'aria-label': ad, onclick: () => { D.draw = sel ? D.draw.filter(x => x !== sel) : []; sel = null; saveDraw(); } }, svg(COP))); }
    if (D.ev.v.length) bar.append(h('span', { class: 'seg' }, E.dugme(D.ev, () => { isle(); serit(); legend(null); })));
    if (!D.intra && !D.f.match(/[WM]/)) bar.append(h('button', { class: 'lnk', 'data-tip': tt('Bu sembol için alarm kur'), onclick: () => bk.open(D.sym + ' ALRT') }, tt('Alarm kur')));
    bar.append(h('span', { class: 'seg' }, resimDugmesi({ t: 'gp', olay: D.ev, title: [D.baslik, DUZ[D.adj], D.unit].filter(Boolean).join(', '), kaynak: D.kaynak, gun: D.intra ? F.tday(D.d[D.d.length - 1]) : D.d[D.d.length - 1] }, bk, resim)));
  }
  function indMenu(at) {
    const has = new Set(D.ind.map(i => i.code)), add = c => () => setInd([...D.ind.map(i => i.id), c.code + c.p.map(x => ':' + x).join('')].join(','));
    menu(at, [{ head: tt('Fiyatın üstünde') }, ...D.cat.filter(c => !c.pane).map(c => ({ label: c.name, on: has.has(c.code), run: add(c) })), { sep: 1 }, { head: tt('Ayrı bölmede') }, ...D.cat.filter(c => c.pane).map(c => ({ label: c.name, on: has.has(c.code), run: add(c) })), { sep: 1 }, { label: tt('Bu göstergeleri varsayılan yap'), run: () => act('gpdef', { ind: D.itext }).then(r => toast(r.msg, 'good')) }]);
  }
  function edit(at, i) {
    if (!i.p.length) return; const v = h('input', { class: 'in', value: i.p.join(','), style: { width: '80px' } });
    const ok = () => { const t = v.value.split(/[;,\s]+/).filter(Boolean).map(x => x.replace(',', '.')); setInd(D.ind.map(x => x === i ? i.code + t.map(q => ':' + q).join('') : x.id).join(',')); };
    v.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Enter') ok(); if (e.key === 'Escape') toolbar(); }); at.replaceWith(v); v.focus(); v.select();
  }
  const saveDraw = debounce(() => { prim.items = D.draw; prim.o.sel = sel; prim.update(); toolbar(); act('draw', { sym: D.sym, items: D.draw }).catch(e => toast(e.message, 'bad')); }, 50);

  function scale() {
    main?.priceScale().applyOptions({ mode: st.pct || D.cmp.length ? L.PriceScaleMode.Percentage : st.log ? L.PriceScaleMode.Logarithmic : L.PriceScaleMode.Normal });
    const q = series.filter(x => x.ust); q.forEach(x => x.s.applyOptions({ visible: !st.pct })); prim.lines = st.pct ? q : []; prim.update();
  }
  // Aralığın ilk günü: getiri tablosundaki gibi, takvim ayı geri gidilen gün ya da öncesindeki kapanış
  const bas = n => { const k = O.n2t(O.geri(O.t2n(D.d[D.d.length - 1]), n)), i = index(k); return i && D.d[i] !== k ? i - 1 : i; };
  function range(n) {
    const N = D.d.length; if (!n || D.intra) { chart.timeScale().fitContent(); return; }
    chart.timeScale().setVisibleLogicalRange({ from: bas(n), to: N + Math.max(2, (N - bas(n)) * .03) });
  }
  // Görünen aralığın değişimi: düğmeyle seçilen dönemde adı, kaydırılıp yakınlaştırılınca iki ucu yazar
  function donem() {
    const r = chart?.timeScale().getVisibleLogicalRange(); if (!r || D.intra || D.olc === 'puan') return null;
    const N = D.d.length - 1, g = RG.find(q => q[0] === st.rn), sec = !free && g?.[1] && O.geri(O.t2n(D.d[N]), g[1]) >= O.t2n(D.d[0]); let i = sec ? bas(g[1]) : Math.max(0, Math.ceil(r.from)), j = sec ? N : Math.min(N, Math.floor(r.to));
    while (i < j && D.c[i] == null) i++; while (j > i && D.c[j] == null) j--; if (!(j > i && D.c[i] > 0)) return null;
    const v = (D.c[j] / D.c[i] - 1) * 100, k = kiyas(sec ? O.geri(O.t2n(D.d[N]), g[1]) : O.t2n(D.d[i]), O.t2n(D.d[j]));
    return O.yazdonem({ ad: sec ? DONEM[g[0]] || g[2] : O.aralik(D.d[i], D.d[j], '', D.d[N]), t: O.yuzde(v), c: F.tone(v, 'pct'), n: k == null ? '' : D.kiyas.n, k: O.yuzde(k), kc: F.tone(k, 'pct') });
  }
  const kiyas = (a, z) => { const K = D.kiyas; if (!K) return null; const al = n => { const i = O.lower(K.d, O.n2t(n) + 1) - 1; return i >= 0 && n - O.t2n(K.d[i]) < 15 ? K.v[i] : null; }, x = al(a), y = al(z); return x && y ? (y / x - 1) * 100 : null; };
  // Tuvalde yazan ölçüyü ekran okuyucu da duyar
  const soyle = () => host.setAttribute('aria-label', [`${D.code} ${D.baslik || ''}`, ...(prim.tmp?.t === 'olc' ? olcum(prim.tmp).map(r => r.map(t => t[0]).join('')) : [])].join(', '));
  // Ölçünün satırları: aralık · değişim · süre; altında iki uç ve kıyas ya da karşılaştırılan seriler
  function olcum(it) {
    const [p, q] = it.a.d <= it.b.d ? [it.a, it.b] : [it.b, it.a], i = index(p.d), j = index(q.d), S = { x: D.d.map(O.t2n) }, ink = css('--ink'), k2 = css('--ink2'), ton = v => css(v > 0 ? '--up' : v < 0 ? '--down' : '--ink'), v = (q.p / p.p - 1) * 100, k = kiyas(O.t2n(p.d), O.t2n(q.d));
    const bir = [[O.aralik(p.d, q.d, '', D.d[D.d.length - 1]) + ' · ', k2], D.olc === 'puan' ? [F.f(q.p - p.p, 'pp'), ink] : [O.yuzde(v), ton(v)], [' · ' + O.sure(S, i, j, D.tam), k2]], sat = [bir, [[`${F.px(p.p, D.dec)} → ${F.px(q.p, D.dec)}`, k2], ...(k == null ? [] : [[` · ${D.kiyas.n} `, k2], [O.yuzde(k), ton(k)]])]];
    for (const x of D.cmp) if (x.v[i] > 0 && x.v[j] != null) { const w = (x.v[j] / x.v[i] - 1) * 100; sat.push([[x.n + ' ', k2], [O.yuzde(w), ton(w)]]); }
    return sat;
  }
  function build(keep) {
    const lr = keep && chart ? chart.timeScale().getVisibleLogicalRange() : RS?.lr || null; chart?.remove(); series = []; off = []; pend = null;
    const ink = css('--ink2'), grid = css('--grid'), up = css('--up'), dn = css('--down'), fmt = v => F.px(v, D.dec);
    const gun = (x, k) => { const z = new Date(typeof x === 'number' ? x * 1000 : typeof x === 'string' ? x : Date.UTC(x.year, x.month - 1, x.day)), ay = F.month3(z.getUTCMonth() + 1); return k === 1 ? ay : `${z.getUTCDate()} ${ay}`; };          // eksende yalın "2" değil "2 Ara"
    chart = L.createChart(host, { autoSize: true, layout: { background: { color: css('--panel') }, textColor: ink, fontFamily: css('--mono'), fontSize: 11 * k, attributionLogo: !RS, panes: { separatorColor: css('--line2'), separatorHoverColor: css('--raise2') } }, grid: { vertLines: { color: grid }, horzLines: { color: grid } }, rightPriceScale: { borderColor: css('--line'), entireTextOnly: true }, timeScale: { borderColor: css('--line'), timeVisible: !!D.intra, secondsVisible: false, rightOffset: 3, minBarSpacing: .3, tickMarkFormatter: (x, k) => k === 1 || k === 2 ? gun(x, k) : null }, crosshair: { mode: L.CrosshairMode.Normal, vertLine: { color: css('--ink3'), labelBackgroundColor: css('--line2') }, horzLine: { color: css('--ink3'), labelBackgroundColor: css('--line2') } }, localization: { locale: 'tr-TR', percentageFormatter: v => F.pct(v, Math.abs(v) < 10 ? 1 : 0, true), timeFormatter: t => D.intra ? new Date(t * 1000).toISOString().slice(11, 16) : typeof t === 'object' ? F.date(t.year * 10000 + t.month * 100 + t.day) : String(t) } });
    const pf = { type: 'custom', formatter: fmt, minMove: 10 ** -D.dec }, t = D.d.map(T);
    const bars = () => D.type === 'ha' ? ha(t) : t.map((x, i) => D.c[i] == null ? { time: x } : D.o[i] == null ? { time: x, open: D.c[i], high: D.c[i], low: D.c[i], close: D.c[i] } : { time: x, open: D.o[i], high: D.h[i] ?? D.c[i], low: D.l[i] ?? D.c[i], close: D.c[i] });
    if ((D.type === 'mum' || D.type === 'ha') && !D.cmp.length) { main = chart.addSeries(L.CandlestickSeries, { upColor: up, downColor: dn, wickUpColor: up, wickDownColor: dn, borderVisible: false, priceFormat: pf }); main.setData(bars()); }
    else { const c = css('--s1'); main = D.type === 'alan' && !D.cmp.length ? chart.addSeries(L.AreaSeries, { lineColor: c, topColor: c + '2a', bottomColor: c + '05', lineWidth: 2 * k, priceFormat: pf }) : chart.addSeries(L.LineSeries, { color: c, lineWidth: 2 * k, priceFormat: pf }); main.setData(t.map((x, i) => D.c[i] == null ? { time: x } : { time: x, value: D.c[i] })); }
    let slot = 1;                                         // 1. renk fiyatın; ötekiler sırayla
    D.cmp.forEach(q => { const c = css(`--s${Math.min(8, ++slot)}`), s = chart.addSeries(L.LineSeries, { color: c, lineWidth: 2 * k, priceFormat: pf, priceLineVisible: false }); s.setData(t.map((x, i) => q.v[i] == null ? { time: x } : { time: x, value: q.v[i] })); series.push({ n: q.n, v: q.v, c, s }); });
    let pane = 0;
    for (const i of D.ind) {
      if (D.cmp.length && !i.pane) continue;             // yüzde karşılaştırmada fiyat üstü göstergeler anlamını yitirir
      const p = i.pane ? ++pane : 0; let my = i.pane ? 0 : slot, prev = null;
      i.s.forEach((q, j) => {
        const kopuk = !i.pane && (q.c === 'up' || q.c === 'down');           // Supertrend: yön dönünce çizgi biter; kitaplık boş günün üstünden bağlar, bağı saydam noktayla keseriz
        let c; if (q.c === 'up' || q.c === 'down') c = css('--' + q.c); else if (q.c?.startsWith?.('same')) c = prev; else if (q.c === 'sign' || q.c === 'dir') c = css('--ink3'); else c = css(`--s${Math.min(8, ++my)}`); prev = c;
        const o = { priceLineVisible: false, lastValueVisible: !!i.pane, priceFormat: i.pane ? { type: 'custom', minMove: .0001, formatter: v => i.code === 'vol' || i.code === 'obv' ? F.big(v) : F.num(v, Math.abs(v) < 10 ? 2 : 1) } : pf };
        let s; if (q.k === 'hist') { s = chart.addSeries(L.HistogramSeries, o, p); s.setData(t.map((x, k) => q.v[k] == null ? { time: x } : { time: x, value: q.v[k], color: (q.c === 'dir' ? D.c[k] >= (D.o?.[k] ?? D.c[k - 1] ?? 0) : q.v[k] >= 0) ? up + '99' : dn + '99' })); }
        else { s = chart.addSeries(L.LineSeries, { ...o, color: c, lineWidth: 1.5 * k, lineStyle: q.c === 'same-dash' ? 2 : 0, lineVisible: q.k !== 'dots', pointMarkersVisible: q.k === 'dots', pointMarkersRadius: 1.4 * k, crosshairMarkerRadius: 3 }, p); s.setData(t.map((x, k) => q.v[k] == null ? { time: x } : { time: x, value: q.v[k], ...(kopuk && k + 1 < t.length && q.v[k + 1] == null ? { color: 'transparent' } : null) })); }
        if (!j) for (const r of i.refs) s.createPriceLine({ price: r, color: css('--ink3'), lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
        series.push({ n: q.n, v: q.v, c: q.k === 'hist' ? null : c, s, vol: i.code === 'vol' || i.code === 'obv', pane: p, ust: !i.pane, dots: q.k === 'dots', dash: q.c === 'same-dash', kopuk });
      });
      if (!i.pane) slot = my;
    }
    const ps = chart.panes(); ps.forEach((p, i) => p.setStretchFactor(i ? 1 : Math.max(3, 5 - ps.length * .3)));
    im = null; isle();
    for (const l of D.lines) main.createPriceLine({ price: l.p, color: css('--accent'), lineWidth: 1, lineStyle: 2, title: l.ad });
    if (D.intra && D.prev) main.createPriceLine({ price: D.prev, color: css('--ink2'), lineWidth: 1, lineStyle: 2, title: tt('Önceki') });
    if (D.intra && D.kap) main.createPriceLine({ price: D.kap, color: css('--ink2'), lineWidth: 1, lineStyle: 1, title: tt('Kapanış') });
    if (!D.intra && D.dis && !D.cmp.length) main.createPriceLine({ price: D.dis.px, color: css('--ink2'), lineWidth: 1, lineStyle: 1, title: DIS[D.dis.k] });
    prim = new Drawings({ index, dec: D.dec, sel, olc: olcum, k }); prim.items = D.draw; prim.ses = D.intra ? D.ses : null; prim.tmp = RS?.tmp || null; main.attachPrimitive(prim); soyle();
    scale();
    // Fiyat ekseninin genişliği ilk çizimden sonra belli olur; aralık bir kez daha uygulanmazsa sol kenar kesilir.
    const place = () => { if (!chart) return; if (lr) chart.timeScale().setVisibleLogicalRange(lr); else range(RG.find(r => r[0] === st.rn)?.[1] ?? 366); };
    free = RS ? RS.free : !!lr; place(); chart.timeScale().subscribeSizeChange(() => { pay(); if (!free) place(); serit(); });
    chart.timeScale().subscribeVisibleLogicalRangeChange(() => { serit(); if (imlec == null) legend(null); });
    chart.subscribeCrosshairMove(e => { imlec = e.logical ?? null; legend(e.logical != null && e.logical >= 0 && e.logical < D.d.length ? Math.round(e.logical) : null); if (pend && e.point) { prim.tmp = { ...pend, b: at(e.point) }; prim.update(); } });
    chart.subscribeClick(click); legend(null); pay(); requestAnimationFrame(() => { if (chart) { legend(null); serit(); } });
  }
  // Kendi alış ve satışların mumun altında ve üstünde ok; öteki olaylar fiyatın altındaki şeritte
  let im = null;
  function isle() {
    const v = (E.acik(D.ev) || []).filter(e => e.k === 'I').map(e => { const i = Math.min(D.d.length - 1, index(e.d)), al = e.y > 0; return { time: T(D.d[i]), position: al ? 'belowBar' : 'aboveBar', shape: al ? 'arrowUp' : 'arrowDown', color: css(al ? '--up' : '--down'), text: al ? tt('Al') : tt('Sat'), size: 1, i }; }).sort((a, b) => a.i - b.i);
    if (im) im.setMarkers(v); else if (v.length) im = L.createSeriesMarkers(main, v);
  }
  function serit() {
    clear(olay); const ts = chart?.timeScale(), r = ts?.getVisibleLogicalRange(), y = chart?.panes()[0].getHeight(), en = ts?.width(), v = r && E.acik(D.ev); olay.style.display = v ? '' : 'none'; if (!v) return;
    olay.setAttribute('width', en / k); olay.style.top = y / k - 30 + 'px';
    const xs = v.filter(e => e.k !== 'I').map(e => ({ ...e, n: Math.min(D.d.length - 1, index(e.d)) })).filter(e => e.n >= r.from - .5 && e.n <= r.to + .5);
    E.ciz(olay, xs, { sx: n => Math.max(8, Math.min(en - 8, ts.logicalToCoordinate(n) / k)), y: 15, bk, gun: n => D.c[n] != null && chart.setCrosshairPosition(D.c[n], T(D.d[n]), main), off: () => { chart?.clearCrosshairPosition(); tip.hide(); } });
  }
  // Fiyat, üstündeki yazıların altından başlar: telefonda yazılar dört beş satıra çıkıyor
  function pay() { const y = chart?.panes()[0].getHeight(); if (y) main.priceScale().applyOptions({ scaleMargins: { top: RS ? .05 : Math.max(.2, Math.min(.45, (leg.offsetHeight + 10) / y)), bottom: Math.max(.1, Math.min(.35, D.ev.v.length ? 34 * k / y : 0)) } }); }
  const at = p => { const l = Math.max(0, Math.min(D.d.length - 1, Math.round(chart.timeScale().coordinateToLogical(p.x) ?? 0))); return { d: D.d[l], p: main.coordinateToPrice(p.y) }; };
  // Ölçünün ucu mumun kapanışına, imleç yakınındaysa en yükseğine, en düşüğüne ya da açılışına oturur
  const uc = p => {
    let l = Math.max(0, Math.min(D.d.length - 1, Math.round(chart.timeScale().coordinateToLogical(p.x) ?? 0))); while (l > 0 && D.c[l] == null) l--;
    let v = D.c[l], m = 9; if (!D.cmp.length && D.ohlc) for (const k of ['h', 'l', 'o']) { const y = D[k][l] == null ? null : main.priceToCoordinate(D[k][l]); if (y != null && Math.abs(y - p.y) < m) { m = Math.abs(y - p.y); v = D[k][l]; } }
    return { d: D.d[l], p: v };
  };
  // Cetvel seçiliyken ya da Shift basılıyken sürükleme grafiği kaydırmaz, ölçer. Ölçü tıklayınca ya da Esc ile gider.
  host.addEventListener('pointerdown', e => {
    if (e.button || !chart || D.intra || !(st.tool === 'olc' || e.shiftKey)) return;
    const k = host.getBoundingClientRect(), nk = m => ({ x: m.clientX - k.left, y: m.clientY - k.top }), p0 = nk(e), id = e.pointerId; if (p0.x > chart.timeScale().width() || p0.y > chart.panes()[0].getHeight()) return;
    e.preventDefault(); e.stopPropagation(); const a = uc(p0); let cek = false; prim.tmp = null; prim.update(); soyle(); chart.applyOptions({ handleScroll: false, handleScale: false });
    const git = m => { if (m.pointerId !== id || !chart || !cek && Math.abs(m.clientX - e.clientX) < 5) return; if (!cek) chart.clearCrosshairPosition(); cek = true; prim.tmp = { t: 'olc', a, b: uc(nk(m)) }; prim.update(); };
    const bit = m => { if (m.pointerId !== id) return; for (const [n, f] of [['pointermove', git], ['pointerup', bit], ['pointercancel', bit]]) removeEventListener(n, f, true); chart?.applyOptions({ handleScroll: true, handleScale: true }); if (cek) { O.ogrendi(); soyle(); if (st.tool) { st.tool = ''; toolbar(); } sustur = true; setTimeout(() => { sustur = false; }, 80); } };
    for (const [n, f] of [['pointermove', git], ['pointerup', bit], ['pointercancel', bit]]) addEventListener(n, f, true);
  }, true);
  let sustur = false;          // sürüklemenin sonundaki tıklama yeni ölçüyü silmesin
  function click(e) {
    if (sustur || !e.point) return;
    if (prim.tmp && !pend) { prim.tmp = null; prim.update(); soyle(); if (st.tool !== 'olc') return; }
    if (!D.candraw || e.paneIndex > 0) return;
    if (!st.tool) { const n = prim.near(e.point.x, e.point.y); if (n !== sel) { sel = n; prim.o.sel = sel; prim.update(); toolbar(); } return; }
    const q = at(e.point); if (q.p == null) return;
    if (st.tool === 'yatay') { D.draw = [...D.draw, { t: 'yatay', a: q }]; st.tool = ''; saveDraw(); return; }
    if (st.tool === 'olc') return;
    if (!pend) { pend = { t: st.tool, a: q }; return; }
    const it = { ...pend, b: q }; pend = null; prim.tmp = null; D.draw = [...D.draw, it]; st.tool = ''; saveDraw();
  }
  function ha(t) { const out = []; let po, pc; D.c.forEach((c, i) => { const o = D.o[i] ?? c, hh = D.h[i] ?? c, l = D.l[i] ?? c, C = (o + hh + l + c) / 4, O = po == null ? (o + c) / 2 : (po + pc) / 2; out.push({ time: t[i], open: O, high: Math.max(hh, O, C), low: Math.min(l, O, C), close: C }); po = O; pc = C; }); return out; }
  function legend(i) {
    const n = D.d.length - 1; if (i == null) i = n; const p = before(i) ?? (D.intra ? D.prev : null), c = D.c[i], ch = p && c != null ? (c / p - 1) * 100 : null, ev = D.ev.v.filter(e => Math.min(n, index(e.d)) === i);
    const it = (l, v, col, cls) => h('span', null, col ? h('i', { style: { background: col } }) : null, l + ' ', h('b', { class: cls || '' }, v));
    clear(leg).append(h('div', null, D.cmp.length ? h('i', { style: { background: css('--s1') } }) : null, h('b', null, D.code), ' ', h('span', { class: 'mute' }, (D.intra ? F.dt(D.d[i]) + yerel(D.d[i]) + (D.ses?.[i] ? ' · ' + DIS[D.ses[i] === 1 ? 'pre' : 'post'] : '') : F.date(D.d[i])) + (D.unit ? ' · ' + D.unit : '')), ' ', D.ohlc && D.o[i] != null ? [it(HARF[0], F.px(D.o[i], D.dec)), it(HARF[1], F.px(D.h[i], D.dec)), it(HARF[2], F.px(D.l[i], D.dec))] : null, it(HARF[3], F.px(c, D.dec)), it('', F.pct(ch, 2, true), null, F.tone(ch, 'pct'))),
      h('div', null, series.map(q => it(q.n, q.vol ? F.big(q.v[i]) : F.px(q.v[i], q.pane ? 2 : D.dec), q.c))), donem() || '', imlec != null && ev.length ? h('div', { class: 'olm' }, ev.map(e => e.t).join(' · ')) : '');
  }
  const key = e => { if ((e.key === 'Delete' || e.key === 'Backspace') && sel && !/INPUT/.test(e.target.tagName)) { e.preventDefault(); e.stopPropagation(); D.draw = D.draw.filter(x => x !== sel); sel = null; saveDraw(); } else if (e.key === 'Escape' && (st.tool || pend || prim.tmp)) { st.tool = ''; pend = null; prim.tmp = null; prim.update(); soyle(); toolbar(); } };
  P.el.addEventListener('keydown', key);
  for (const e of ['wheel', 'pointerdown', 'touchstart']) host.addEventListener(e, x => { if (!x.shiftKey && st.tool !== 'olc') free = true; }, { passive: true });
  // Resimde yazılar ve olay şeridi resmin kendi ölçüsündedir, tuval k kat büyük çizilip küçültülür. Kendi işlemlerin ve alarmların resme girmez.
  async function resim(b, x, boy, en, kat) {
    const w = en - 44, q = kat / devicePixelRatio, kap = h('div', { class: 'rsk', style: { width: w * q + 'px', height: boy * q + 'px' } }); document.body.append(kap);
    const g = mount(kap, { ...D, ev: { v: D.ev.v.filter(e => e.k !== 'I') }, lines: [], candraw: false }, { ...bk, resim: { k: q, free, lr: chart.timeScale().getVisibleLogicalRange(), tmp: pend ? null : prim.tmp }, states: { gp: { ...st, tool: '' } } });
    try { for (let i = 0; i < 4; i++) await kare(); return g.al(w, boy); } finally { g.destroy(); kap.remove(); }
  }
  function al(w, boy) {
    legend(null); serit(); const c = chart.takeScreenshot(); c.style.cssText = `display:block;width:${w}px;height:${boy}px`;
    return h('div', null, leg, h('div', { style: { position: 'relative' } }, c, olay));
  }
  st.rn ||= P.app.settings?.gp_range || '1Y'; if (!RS) toolbar(); build(false);
  return {
    al,
    update(d) { const same = d.key === D.key; D = d; sel = null; toolbar(); build(same); },
    // Yazdırırken tuval boş kalır; grafiğin yerine resmi konur
    still() { if (!chart) return null; const i = new Image(); i.src = chart.takeScreenshot().toDataURL(); i.style.width = '100%'; chart.remove(); chart = null; clear(host).append(i); return i.decode(); },
    destroy() { P.el.removeEventListener('keydown', key); closeMenu(); chart?.remove(); chart = null; },
  };
}
