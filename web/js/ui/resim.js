// Grafiği paylaşılacak bir resme çevirir: 1200×675, iki kat çözünürlükte PNG; dosyaya ya da panoya.
// Grafik ekran dışında, panelin boyundan bağımsız hep aynı ölçüde yeniden kurulur; sonra o parçanın DOM'u gezilip tuvale çizilir. <img> ve foreignObject yok:
// dış kaynak yüklenmez, CSP'ye takılmaz, yazı tipi sayfanın kendi yazı tipidir. Tutar içeren grafikte (gizli) sayılar yüzdeye çevrilir.
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { tt } from '../core/dil.js';
import { toast } from './toast.js';
import { menu } from './menu.js';
import { geri, t2n } from './olcer.js';
import { anahtar } from './olay.js';

const EN = 720, PX = 2400, SVG = 'http://www.w3.org/2000/svg';
const fin = v => typeof v === 'number' && isFinite(v), kare = () => new Promise(r => requestAnimationFrame(r));

// yap(b, bk, boy, en, kat): grafiği verilen boyda kuran işlev; dogal: boyu içeriğinden belli olan grafik (yatay çubuk, renkli tablo)
export function dugme(b, bk, yap, { dogal } = {}) {
  const al = () => png(b, bk, yap, dogal), ad = () => `${[bk.panel?.doc?.sym?.code, b.title || bk.panel?.doc?.title].filter(Boolean).join(' ')}`;
  const dene = f => Promise.resolve().then(f).catch(e => { console.error(e); toast(tt('Resim hazırlanamadı'), 'bad'); });
  return h('button', { 'data-tip': tt('Grafiği paylaşılacak bir resim olarak kaydet ya da kopyala'), 'aria-haspopup': 'menu', onclick: e => menu(e.currentTarget, [
    { label: tt('Resmi kaydet'), sub: 'PNG', run: () => dene(async () => indir(await al(), ad())) },
    window.ClipboardItem && navigator.clipboard?.write ? { label: tt('Resmi kopyala'), run: () => dene(async () => { await navigator.clipboard.write([new ClipboardItem({ 'image/png': al() })]); toast(tt('Resim kopyalandı'), 'good'); }) } : null,
    gizli(b, bk) ? { head: tt('Tutar yazılmaz, yüzde yazılır') } : null]) }, tt('Resim'));
}
function indir(blob, ad) {
  const a = h('a', { href: URL.createObjectURL(blob), download: `${F.fold(ad).replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || tt('grafik')}-${F.today()}.png` });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// -- tutarı saklama --
// Ekran söylemediyse: kişisel ekranlarda para biçimindeki grafik tutarlıdır
export function gizli(b, bk) {
  const fs = bk.panel?.app?.fns, kisisel = fs && fs.get(bk.panel.st.fn)?.grp === fs.get('PORT')?.grp;
  return b.gizli ?? (kisisel && /^(n0|n2|px|big)$/.test(b.f || 'n2') && !/%/.test(b.title || ''));
}
function gizle(b, st = {}) {
  b = { ...b, title: b.title?.replace(/, [^,%]{1,14}$/, '') };          // başlığın sonundaki para birimi: "Toplam kârın kaynağı, TL"
  const tum = b.series?.flatMap(q => q.v) || b.v?.flat() || [], top = tum.reduce((a, v) => a + (fin(v) ? Math.abs(v) : 0), 0) || 1, pay = v => fin(v) ? v / top * 100 : v, payi = tt('toplamın yüzdesi olarak');
  if (b.t === 'heat') return { ...b, v: b.v.map(r => r.map(pay)), f: 'pc', dec: 1, tips: null, lo: null, hi: null, note: null, sub: payi };
  if (b.t === 'bars' || b.t === 'line' && b.series.every(q => q.kind === 'hist')) return { ...b, series: b.series.map(q => ({ ...q, f: null, v: q.v.map(pay) })), refs: [], f: 'pc', dec: 1, lo: null, hi: null, note: null, sub: payi };
  if (b.t === 'riskler') { const D = b.data, k = D.q[50][0] || 1, o = v => v?.map(x => x / k * 100); return { ...b, note: null, sub: tt('dönemin başı %100'), data: { ...D, q: Object.fromEntries(Object.entries(D.q).map(([p, v]) => [p, o(v)])), paid: o(D.paid), safe: o(D.safe), target: D.target ? D.target / k * 100 : D.target } }; }
  if (b.t !== 'line') return { ...b, note: null };
  const q = b.series.find(x => !st.off?.[x.name]) || b.series[0], a = st.range ? geri(Math.max(...b.series.map(x => t2n(x.d[x.d.length - 1]))), st.range) : -Infinity, i = q.d.findIndex((d, n) => t2n(d) >= a && q.v[n] > 0);
  // Para girişi olan seride dönemin başı ölçü olmaz (ilk yatırılan azsa son değer yüzde binler çıkar); yanındaki yatırılan paraya oranlanır
  const y = b.series.find(x => x.kind === 'step')?.v.filter(fin).pop(), k = y > 0 ? y : i < 0 ? top : q.v[i], o = v => fin(v) ? v / k * 100 : v;
  return { ...b, series: b.series.map(x => ({ ...x, f: null, v: x.v.map(o) })), refs: (b.refs || []).map(r => [o(r[0]), ...r.slice(1)]), f: 'pc', dec: 0, olc: b.olc || (y > 0 ? 'puan' : 'yuzde'), donem: b.donem ?? true, note: null, sub: y > 0 ? tt('yatırılan para %100') : tt('dönemin başı %100') };
}

// -- resmin çevresi: başlık, dönem, kaynak, tarih, programın adı --
// Resim tek başına okunur: ekranın alt başlığı (para, dönem, evren) yoksa seçili denetimler yazar
const baglam = doc => doc.sub || (doc.controls || []).filter(c => c.label && c.options && c.value != null).slice(0, 3).map(c => c.options.find(o => String(o[0]) === String(c.value))?.[1]).filter(Boolean).join(', ');
// Sembol listesi alan ekranda (COMP, CORR) çizilen birden çok varlıksa başlık ilk sembolün adı olmaz
const coklu = (b, bk) => !!bk.panel?.app?.fns?.get(bk.panel.st.fn)?.liste && Math.max(b.series?.length || 0, b.cats?.length || 0, b.rows?.length || 0, b.pts?.length || 0) > 1;
function gun(b, doc) {
  const d = b.t === 'line' ? Math.max(...b.series.flatMap(q => q.d.filter((x, i) => fin(q.v[i]) && !(q.fc && x > q.fc)).slice(-1))) : b.gun || 0;
  if (d > 0) return b.xf === 'y' ? F.f(d, 'y') : b.xf === 'ym' ? F.ym(d) : F.dayLong(d);
  const s = (doc.src || []).map(q => String(q.as_of || '').slice(0, 10)).filter(Boolean).sort().pop(); return F.dayLong(s ? +s.replaceAll('-', '') : F.today());
}
export async function png(b, bk, yap, dogal) {
  const doc = bk.panel?.doc || {}, y = coklu(b, bk) ? null : doc.sym, st = bk.state || {}, sakla = gizli(b, bk); if (sakla) b = gizle(b, st);
  const kaynak = b.kaynak ? [b.kaynak] : [...new Set((doc.src || []).filter(q => q.as_of || q.status || /tablo/.test(q.note || '')).map(q => q.src))], bas = [b.title, sakla ? '' : b.birim, b.sub].filter(Boolean).join(', ');
  const dg = h('div', { class: 'dg' }), gv = h('div', { class: 'gv' + (dogal ? ' or' : '') }), im = h('p', { hidden: true }), ust = y ? '' : doc.title || b.title, alt = bas === ust ? '' : bas || (y ? doc.title : ''), cv = sakla || b.t === 'gp' ? '' : baglam(doc);
  const kap = h('div', { class: 'rsm', 'aria-hidden': 'true', inert: true },
    h('header', null, h('div', null, h('h1', null, y ? [h('b', null, y.code), ' ', y.name] : ust), alt ? h('h2', null, alt) : null, cv && !cv.split(', ').every(t => F.fold(alt).includes(F.fold(t))) ? h('h3', null, cv) : null), dg), gv,
    im, !sakla && b.note?.length < 130 ? h('p', null, b.note.replaceAll('`', '')) : null, h('footer', null, h('span', null, kaynak.length ? `${tt('Kaynak:')} ${kaynak.slice(0, 3).join(', ')} · ` : '', gun(b, doc)), h('b', null, bk.panel?.app?.ad || '')));
  document.body.append(kap);
  try {
    let en, H;
    // Boyu içeriğinden belli olan grafikte yerleşim, içeriğin sığdığı en dar ölçüde kurulur: yazı büyük kalır. 16:9'a hiç sığmıyorsa resim uzar.
    for (const [w, k] of dogal ? [...[440, 520, 600, 720, 840, 960, 1100].map(w => [w, 675 / 1200]), ...[720, 840, 960, 1100].map(w => [w, 1.25]), [1100, 99]] : [[EN, 675 / 1200]]) {
      en = w; kap.style.width = en + 'px'; clear(gv); clear(dg); H = Math.round(en * 675 / 1200); let boy = H - kap.offsetHeight, f = 0;
      for (let i = 0; i < 4; i++) {
        clear(gv).append(await yap(b, { ...bk, state: { range: st.range, base: st.base, log: st.log, off: { ...st.off }, olc: st.olc } }, Math.max(80, boy), en, PX / en)); await hazir(gv); sadele(gv, dg);
        const a = anahtar([...gv.querySelectorAll('.oi text')].map(e => e.textContent)); im.textContent = a; im.hidden = !a;
        f = kap.offsetHeight - H; if (dogal || Math.abs(f) < 1) break; boy -= f;
      }
      if (!dogal || kap.offsetHeight <= Math.round(en * k) && [...gv.querySelectorAll('table,svg')].every(e => e.getBoundingClientRect().width <= gv.clientWidth + 1)) break;
    }
    kap.style.height = Math.max(H, kap.offsetHeight) + 'px'; await document.fonts?.ready; await kare();
    return await new Promise((r, x) => boya(kap, PX / en).toBlob(q => q ? r(q) : x(new Error('PNG')), 'image/png'));
  } finally { kap.remove(); }
}
// Çizim, genişlik belli olunca (ResizeObserver) gelir
async function hazir(gv) { for (let i = 0; i < 60; i++) { await kare(); if ([...gv.querySelectorAll('.ch,.tr')].every(e => e.childNodes.length)) return; } }
// Düğmeler ve kapatılmış seriler resme girmez; dönemin getirisi başlığın karşısına, büyük yazılır
function sadele(gv, dg) {
  for (const e of gv.querySelectorAll('.cl .rg,.cl>button[aria-pressed=false]')) e.remove();
  const d = gv.querySelector('.gdn'), q = d?.dn; d?.remove();
  if (q) clear(dg).append(h('b', { class: q.c || null }, q.t), h('div', null, q.ad, q.n ? [` · ${q.n} `, h('span', { class: q.kc || null }, q.k)] : null));
  for (const e of gv.querySelectorAll('.cl')) if (!e.childElementCount) e.remove();
}

// -- DOM'dan tuvale --
const bos = c => !c || c === 'none' || c === 'transparent' || /^rgba\(.*, 0\)$/.test(c), say = v => parseFloat(v) || 0;
export function boya(kok, kat) {
  const o = kok.getBoundingClientRect(), c = h('canvas', { width: Math.round(o.width * kat), height: Math.round(o.height * kat) }), g = c.getContext('2d');
  const yer = (m = { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 }) => g.setTransform(kat * m.a, kat * m.b, kat * m.c, kat * m.d, kat * (m.e - o.left), kat * (m.f - o.top));
  const yazi = cs => { g.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`; g.textAlign = 'left'; g.textBaseline = 'alphabetic'; };
  const sekil = e => {
    const n = k => e[k].baseVal.value, p = new Path2D(e.tagName === 'path' ? e.getAttribute('d') : undefined);
    if (e.tagName === 'rect') { const r = Math.min(n('rx') || n('ry'), n('width') / 2, n('height') / 2); r && p.roundRect ? p.roundRect(n('x'), n('y'), n('width'), n('height'), r) : p.rect(n('x'), n('y'), n('width'), n('height')); }
    else if (e.tagName === 'circle') p.arc(n('cx'), n('cy'), n('r'), 0, 7);
    else if (e.tagName === 'ellipse') p.ellipse(n('cx'), n('cy'), n('rx'), n('ry'), 0, 0, 7);
    else if (e.tagName === 'line') { p.moveTo(n('x1'), n('y1')); p.lineTo(n('x2'), n('y2')); }
    else if (e.points) { [...e.points].forEach((q, i) => i ? p.lineTo(q.x, q.y) : p.moveTo(q.x, q.y)); if (e.tagName === 'polygon') p.closePath(); }
    return p;
  };
  const kalem = cs => { g.strokeStyle = cs.stroke; g.lineWidth = say(cs.strokeWidth); g.setLineDash(cs.strokeDasharray === 'none' ? [] : cs.strokeDasharray.split(/[ ,]+/).map(say)); g.lineJoin = cs.strokeLinejoin; g.lineCap = cs.strokeLinecap; };
  const svg = (e, al) => {
    const cs = getComputedStyle(e); if (cs.display === 'none' || /^(clipPath|defs|title|style)$/.test(e.tagName)) return;
    al *= +cs.opacity; g.save();
    const kes = e.getAttribute('clip-path')?.match(/#([^)"']+)/), q = kes && kok.querySelector('#' + CSS.escape(kes[1]))?.firstElementChild; if (q) { yer(q.getScreenCTM()); g.clip(sekil(q)); }
    if (e.tagName === 'svg' || e.tagName === 'g') for (const x of e.children) svg(x, al);
    else if (cs.visibility !== 'hidden') {
      yer(e.getScreenCTM()); const dolgu = !bos(cs.fill) && e.tagName !== 'line', cizgi = !bos(cs.stroke) && say(cs.strokeWidth) > 0; if (dolgu) g.fillStyle = cs.fill; if (cizgi) kalem(cs);
      const F_ = f => { g.globalAlpha = al * +cs.fillOpacity; f(); }, S_ = f => { g.globalAlpha = al * +cs.strokeOpacity; f(); };
      if (e.tagName === 'text') {
        yazi(cs); let n = 0;
        for (const t of e.childNodes) { const m = t.textContent; if (!m || n >= e.getNumberOfChars()) continue; const p = e.getStartPositionOfChar(n); n += m.length; if (cizgi) S_(() => g.strokeText(m, p.x, p.y)); if (dolgu) F_(() => g.fillText(m, p.x, p.y)); }
      } else { const p = sekil(e); if (dolgu) F_(() => g.fill(p)); if (cizgi) S_(() => g.stroke(p)); }
    }
    g.restore();
  };
  const metin = (n, cs, al, son) => {
    if (!n.data.trim()) return;
    const q = document.createRange(), sat = []; let s = null;
    for (let i = 0; i < n.data.length; i++) {
      q.setStart(n, i); q.setEnd(n, i + 1); const r = q.getClientRects()[0]; if (!r || !r.width) continue;
      if (!s || Math.abs(r.top - s.y) > 3) sat.push(s = { t: '', x: r.left, y: r.top, h: r.height });
      if (s.kes) continue; if (r.right > son - r.width && i < n.data.length - 1) { s.t += '…'; s.kes = true; continue; } s.t += n.data[i];
    }
    yazi(cs); g.fillStyle = cs.color; g.globalAlpha = al;
    const gl = cs.textShadow !== 'none' && cs.textShadow.match(/^(rgba?\([^)]*\)) (-?[\d.]+)px (-?[\d.]+)px ([\d.]+)px/); if (gl) [g.shadowColor, g.shadowOffsetX, g.shadowOffsetY, g.shadowBlur] = [gl[1], gl[2] * kat, gl[3] * kat, gl[4] * kat];
    for (const x of sat) { const m = g.measureText(x.t), u = m.fontBoundingBoxAscent; g.fillText(x.t, x.x, x.y + x.h * u / (u + m.fontBoundingBoxDescent)); }
    g.shadowColor = 'transparent';
  };
  const html = (e, al) => {
    const cs = getComputedStyle(e); if (cs.display === 'none') return;
    const r = e.getBoundingClientRect(), p = new Path2D(), yc = Math.min(say(cs.borderTopLeftRadius), r.width / 2, r.height / 2); al *= +cs.opacity;
    yc && p.roundRect ? p.roundRect(r.left, r.top, r.width, r.height, yc) : p.rect(r.left, r.top, r.width, r.height);
    g.save(); yer(); g.globalAlpha = al;
    if (cs.visibility !== 'hidden') {
      if (!bos(cs.backgroundColor)) { g.fillStyle = cs.backgroundColor; g.fill(p); }
      // Yatay geçiş (renk anahtarı) ve yinelenen kesik (kesik çizginin anahtarı)
      const gr = /gradient/.test(cs.backgroundImage) && [...cs.backgroundImage.matchAll(/(rgba?\([^)]*\))(?: ([\d.]+)px)?/g)], kes = gr?.length && cs.backgroundImage.startsWith('repeating') && say(gr[gr.length - 1][2]);
      if (kes) for (let x = 0; x < r.width; x += kes) gr.forEach((q, i) => { const n = gr[i + 1]; if (n?.[1] === q[1] && !bos(q[1])) { g.fillStyle = q[1]; g.fillRect(r.left + x + +q[2], r.top, Math.min(n[2] - q[2], r.width - x - q[2]), r.height); } });
      else if (gr?.length > 1) { const f = g.createLinearGradient(r.left, 0, r.right, 0); gr.forEach((q, i) => f.addColorStop(i / (gr.length - 1), q[1])); g.fillStyle = f; g.fill(p); }
      for (const [k, x, y, w, hh] of [['Top', r.left, r.top, r.width, 0], ['Bottom', r.left, r.bottom, r.width, 0], ['Left', r.left, r.top, 0, r.height], ['Right', r.right, r.top, 0, r.height]]) {
        const w0 = cs[`border${k}Style`] === 'none' ? 0 : say(cs[`border${k}Width`]), renk = cs[`border${k}Color`]; if (!w0 || bos(renk)) continue;
        g.fillStyle = renk; g.fillRect(k === 'Right' ? x - w0 : x, k === 'Bottom' ? y - w0 : y, w || w0, hh || w0);
      }
    }
    if (cs.overflowX !== 'visible') g.clip(p);
    const son = cs.textOverflow === 'ellipsis' && e.scrollWidth > e.clientWidth ? r.right - say(cs.paddingRight) : Infinity;
    for (const n of e.childNodes) { yer(); if (n.nodeType === 3) { if (cs.visibility !== 'hidden') metin(n, cs, al, son); } else if (n.nodeType === 1) n.namespaceURI === SVG ? svg(n, al) : n.tagName === 'CANVAS' ? tuval(n, al) : html(n, al); }
    g.restore();
  };
  const tuval = (n, al) => { const r = n.getBoundingClientRect(); g.globalAlpha = al; g.imageSmoothingQuality = 'high'; g.drawImage(n, r.left, r.top, r.width, r.height); };
  html(kok, 1); return c;
}
