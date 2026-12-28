// DURUM: her şey çalışıyor mu? Işıkların rengini ve sözünü sunucu belirler (bt/model/durum.py); burası çizer ve canlı tutar.
import { h, s, clear, debounce, rove } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act, get, on, tell } from '../core/net.js';
import { href, link } from '../ui/blocks.js';
import * as tip from '../ui/tip.js';
import { toast } from '../ui/toast.js';
import { tt } from '../core/dil.js';

export const SIM = { yesil: '●', sari: '▲', kirmizi: '■', gri: '○' };
const SOZ = { yesil: tt('çalışıyor'), sari: tt('gecikti'), kirmizi: tt('çalışmıyor'), gri: tt('bekliyor') }, RENK = ['kirmizi', 'sari', 'gri', 'yesil'];
const SAAT = { y: [tt('alındı'), 'yesil'], s: [tt('aksadı'), 'sari'], r: [tt('alınamadı'), 'kirmizi'], n: [tt('internet yoktu'), 'gri'], b: [tt('denenmedi'), ''], k: [tt('program kapalıydı'), ''] }, BOY = { y: 9, s: 13, r: 18, n: 6, b: 3, k: 2 };
const EN = 5, YUK = 18;      // saat çubuğunun adımı ve şeridin yüksekliği
const soz = r => r.kapali ? tt('kapalı') : r.uyari ? tt('uyarı') : SOZ[r.renk], isik = r => h('span', { class: 'ik', 'data-r': r.renk, role: 'img', 'aria-label': soz(r) }, SIM[r.renk]);
const UYARI = { renk: 'sari', uyari: true }, KAPALI = { renk: 'gri', kapali: true };      // gecikme olmayan sarı ve kullanıcının kapattığı kaynak ayrı sayılır
const SAY = [{ renk: 'kirmizi' }, { renk: 'sari' }, UYARI, { renk: 'gri' }, { renk: 'yesil' }, KAPALI];
const cumle = (...x) => x.filter(Boolean).map(q => /[.!?]$/.test(q) ? q : q + '.').join(' ');

export function mount(root, data, bk) {
  let v = data, fark = 0, dolu = false, kopuk = false, son = 0;
  const acik = new Set(bk.states.durum || []), satir = new Map(), kutu = new Map();
  const simdi = () => Date.now() / 1000 + fark;
  const once = t => { const x = simdi() - t; return x < 60 ? tt('az önce') : x < 5400 ? tt`${Math.round(x / 60)} dk önce` : x < 129600 ? tt`${Math.round(x / 3600)} saat önce` : tt`${Math.round(x / 86400)} gün önce`; };
  const sonra = t => { const x = t - simdi(); return x < 45 ? tt('birazdan') : x < 5400 ? tt`${Math.max(1, Math.round(x / 60))} dk sonra` : x < 129600 ? tt`${Math.round(x / 3600)} saat sonra` : tt`${Math.round(x / 86400)} gün sonra`; };
  const dene = async (k, b) => {
    if (b) b.disabled = true;
    try { const r = await act('durum', { k }); toast(r.msg || tt('Deneniyor'), 'good'); } catch (e) { toast(tell(e), 'bad'); }
    yenile(400);
    if (b) setTimeout(() => { b.disabled = false; }, 1500);
  };

  // -- en üstteki hüküm --
  const bas = h('section', { class: 'dh', role: 'status' }), ik = h('span', { class: 'dl', 'aria-hidden': 'true' }), ad = h('h2'), alt = h('p'), say = h('div', { class: 'dsay' });
  const hep = h('button', { class: 'bt go', 'data-d': 'hepsi', onclick: () => dene('hepsi') }), an = h('small', { class: 'mute' }), cub = h('span', { class: 'pr', hidden: true }, h('i'));
  bas.append(ik, h('div', { class: 'dm' }, ad, alt, say), h('div', { class: 'dg' }, hep, cub, an));
  const kart = h('div', { class: 'dk' }), tb = h('table', { class: 'dt' }), lej = h('p', { class: 'bn' });
  root.append(bas, kart, tb, lej);

  function hukum() {
    const q = kopuk ? { renk: 'kirmizi', baslik: tt('Programa ulaşılamıyor'), alt: tt('Terminalin kendisi yanıt vermiyor; penceresi kapanmış olabilir. Aşağıdaki ışıklar son bilinen durumdur. Programı yeniden başlatınca bu sayfa kendiliğinden bağlanır.'), say: v.hukum.say } : v.hukum;
    if (bas.dataset.r !== q.renk) { bas.dataset.r = q.renk; ik.textContent = SIM[q.renk]; }
    if (ad.textContent !== q.baslik) ad.textContent = q.baslik;
    if (alt.textContent !== q.alt) alt.textContent = q.alt;
    const s1 = (r, n, tip) => h('span', { class: n ? '' : 'mute', 'data-tip': tip }, isik(r), ` ${n} ${soz(r)}`), s0 = r => s1({ renk: r }, q.say[r]);
    clear(say).append(s0('yesil'), s0('sari'), q.say.uyari ? s1(UYARI, q.say.uyari, tt('Kendiliğinden geçmeyebilir; ne yapacağın aşağıda yazar')) : '', s0('kirmizi'), s0('gri'), q.say.kapali ? s1(KAPALI, q.say.kapali, tt('Ayarlardan kapattığın kaynaklar; sorun sayılmaz')) : '');
    const d = v.dene;
    hep.disabled = kopuk || d.surer; hep.textContent = d.surer ? tt`Deneniyor, ${d.i + 1}/${d.n}` : tt('Şimdi hepsini dene');
    hep.dataset.tip = d.surer ? d.ad : tt('Yeşil olmayanları ve küçük bir istekle sınanabilenleri sırayla dener. Kaynakları yormamak için en sık beş dakikada bir.');
    cub.hidden = !d.surer; cub.firstChild.style.width = Math.round(100 * (d.n ? d.i / d.n : 0)) + '%';
    an.textContent = d.surer ? d.ad : tt`Son denetim ${F.time(v.t) + ':' + String(Math.floor(v.t % 60)).padStart(2, '0')}` + (d.not && d.bekle ? `, ${d.not}` : '');
  }

  // -- ilgilenilecekler: neden, neyi etkiliyor, ne yapmalı --
  let kartlar = '';
  function sorunlar() {
    const q = [...v.satir.filter(r => r.renk === 'kirmizi' || r.renk === 'sari'), ...v.borsa.filter(b => b.renk === 'kirmizi' || b.renk === 'sari').map(b => ({ ...b, ad: tt`${b.ad} borsası`, ekran: [b.cmd], soz: 'MKT ' + b.ad, k: 'borsalar' }))].sort((a, b) => RENK.indexOf(a.renk) - RENK.indexOf(b.renk));
    const k = JSON.stringify(q.map(r => [r.id, r.renk, r.neden, r.etki, r.yap, r.surer])); if (k === kartlar) return; kartlar = k;
    const odak = kart.contains(document.activeElement) ? document.activeElement.dataset.d : '';
    clear(kart).append(...q.slice(0, 12).map(r => h('article', { class: 'dq', 'data-r': r.renk }, isik(r), h('div', null,
      h('h3', null, r.ad, h('small', null, ' ' + soz(r))), h('p', null, h('b', null, tt('Neden:') + ' '), cumle(r.neden) || tt('Bilinmiyor.')),
      r.etki || r.ekran?.length ? h('p', null, h('b', null, tt('Neyi etkiliyor:') + ' '), r.etki ? cumle(r.etki) + ' ' : '', r.ekran?.length ? h('span', { class: 'mute' }, tt('Ekranlar:') + ' ', r.ekran.flatMap((c, i) => [i ? ', ' : '', link(bk, c, r.soz || c)])) : null) : null,
      r.yap ? h('p', null, h('b', null, tt('Ne yapmalı:') + ' '), cumle(r.yap)) : null),
      r.dene ? h('button', { class: 'bt', 'data-d': r.id, disabled: r.surer, onclick: e => dene(r.k || r.id, e.currentTarget) }, r.surer ? tt('deneniyor') : tt('şimdi dene')) : null)),
      q.length > 12 ? h('p', { class: 'bn' }, tt`${q.length - 12} konu daha aşağıdaki listede.`) : '');
    if (odak) kart.querySelector(`[data-d="${odak}"]`)?.focus();
  }

  // -- son 48 saat: her çubuk bir saat; uzunluk ve renk birlikte durumu anlatır --
  const zaman = i => { const t = (v.serit.bas + i) * 3600; return `${F.short(F.tday(t))} ${F.time(t)}–${F.time(t + 3600)}`; };
  function serit(d, n, kim) {
    const yol = {}; [...d].forEach((c, i) => { yol[c] = (yol[c] || '') + `M${i * EN} ${YUK - BOY[c]}h${EN - 2}v${BOY[c]}h${2 - EN}z`; });
    const t = {}; for (const c of d) t[c] = (t[c] || 0) + 1;
    const e = s('svg', { class: 'ds', viewBox: `0 0 ${d.length * EN - 2} ${YUK}`, preserveAspectRatio: 'none', role: 'img', 'aria-label': tt`${kim}, son ${d.length} saat: ${Object.entries(SAAT).filter(([c]) => t[c]).map(([c, [l]]) => tt`${t[c]} saat ${l}`).join(', ')}` }, Object.entries(yol).map(([c, p]) => s('path', { d: p, class: 'c-' + c })));
    e.addEventListener('pointermove', x => {
      const r = e.getBoundingClientRect(), i = Math.max(0, Math.min(d.length - 1, Math.floor((x.clientX - r.left) / r.width * d.length))), q = n?.[i];
      tip.show(x.clientX, x.clientY, tip.rows(zaman(i), [{ name: kim, value: SAAT[d[i]][0] }, ...(q ? [{ name: tt('Başarılı istek'), value: F.num(q[0], 0) }, { name: tt('Başarısız istek'), value: F.num(q[1], 0) }] : [])]));
    });
    e.addEventListener('pointerleave', tip.hide);
    return e;
  }
  const seritOf = r => {
    if (r.id === 'internet' || r.id === 'isler') return [v.serit.acik, null, r.id === 'isler' ? tt('Program') : tt('Bağlantı')];
    const k = r.kaynak[0]; if (!k) return null;
    const q = v.serit.kaynak[k]; return [q?.d || v.serit.bos, q?.n, v.adlar[k] || k];
  };

  // -- satırlar --
  const degis = (e, t) => { if (e.textContent !== t) e.textContent = t; };
  function yeni(r) {
    const q = { tr: h('tr', { class: 'r' }), ik: h('td', { class: 'di' }), ad: h('button', { class: 'da', 'aria-expanded': 'false', onclick: () => { acik.has(r.id) ? acik.delete(r.id) : acik.add(r.id); bk.states.durum = [...acik]; ciz(satir.get(r.id).r); } }), ne: h('span', { class: 'dn' }), son: h('td', { class: 'ds1', 'data-l': tt('Son alım') }), veri: h('td', { class: 'ds2', 'data-l': tt('Veri') }), sira: h('td', { class: 'ds3', 'data-l': tt('Sıradaki') }), se: h('td', { class: 'ds4' }), de: h('td', { class: 'dd1' }) };
    q.tr.append(q.ik, h('td', { class: 'dad' }, q.ad, q.ne), q.son, q.veri, q.sira, q.se, q.de);
    satir.set(r.id, q); return q;
  }
  function ciz(r) {
    const q = satir.get(r.id) || yeni(r), once0 = q.r; q.r = r;
    if (q.renk !== r.renk + soz(r)) { q.renk = r.renk + soz(r); clear(q.ik).append(isik(r)); q.tr.dataset.r = r.renk; }
    degis(q.ad, r.ad); degis(q.ne, r.renk === 'yesil' ? r.ne : r.neden || r.ne);
    degis(q.son, r.son ? once(r.son) : r.grup === tt('Program') && !r.isler.length ? '' : '–'); if (r.son) q.son.dataset.tip = tt`Son başarılı alım ${F.dt(r.son)}`;
    degis(q.veri, r.veri || (r.renk === 'yesil' || r.grup === tt('Program') ? '' : '–'));
    degis(q.sira, r.surer ? tt('şimdi alınıyor') : r.istek ? tt('ekran açılınca') : r.sira ? sonra(r.sira) : '');
    if (r.dene !== !!q.b) { q.b?.remove(); q.b = r.dene ? h('button', { class: 'db', 'data-d': r.id, 'aria-label': tt`${r.ad}: şimdi dene`, onclick: e => dene(r.id, e.currentTarget) }, tt('şimdi dene')) : null; if (q.b) q.de.append(q.b); }
    if (q.b) { q.b.disabled = r.surer || kopuk; degis(q.b, r.surer ? tt('sürüyor') : tt('şimdi dene')); }
    const x = seritOf(r), k = x ? x[0] + JSON.stringify(x[1]) : ''; if (q.k !== k) { q.k = k; clear(q.se).append(...(x ? [serit(...x)] : [])); }
    const a = acik.has(r.id); q.ad.setAttribute('aria-expanded', String(a));
    if (!a) { q.dd?.remove(); q.dd = null; } else if (!q.dd || JSON.stringify(once0) !== JSON.stringify(r)) { const y = ayrinti(r); q.dd ? q.dd.replaceWith(y) : q.tr.after(y); q.dd = y; }
    return q;
  }
  function ayrinti(r) {
    const sat = (k, ...x) => x.some(y => y != null && y !== '') ? h('div', null, h('dt', null, k), h('dd', null, x)) : null, x = seritOf(r)?.[1], n = x ? Object.values(x).reduce((a, q) => [a[0] + q[0], a[1] + q[1]], [0, 0]) : null;
    return h('tr', { class: 'dd' }, h('td', { colspan: 7 }, h('dl', null, sat(tt('Ne işe yarar'), r.ne), r.renk === 'yesil' ? sat(tt('Not'), r.neden && cumle(r.neden)) : [sat(tt('Neden'), r.neden && cumle(r.neden)), sat(tt('Neyi etkiliyor'), r.etki && cumle(r.etki)), sat(tt('Ne yapmalı'), r.yap && cumle(r.yap))],
      r.ekran.length ? sat(tt('Beslediği ekranlar'), r.ekran.flatMap((c, i) => [i ? ', ' : '', link(bk, c, c)])) : null, sat(tt('Kaynak'), r.kaynak.map(k => v.adlar[k] || k).join(', ')), sat(tt('Işığın kuralı'), r.kural && cumle(r.kural)), n ? sat(tt('Son 48 saat'), tt`${F.num(n[0], 0)} başarılı, ${F.num(n[1], 0)} başarısız istek`) : null)));
  }

  // -- dünya borsaları --
  const bg = h('div', { class: 'dbx' });
  let borsalar = '', tur;
  function borsa() {
    const k = JSON.stringify(v.borsa); if (k === borsalar) return; borsalar = k;
    const odak = bg.contains(document.activeElement) ? document.activeElement.dataset.b : '', g = new Map();
    for (const b of v.borsa) g.set(b.bolge, [...(g.get(b.bolge) || []), b]);
    clear(bg).append(...[...g].map(([ad, xs]) => h('div', { class: 'dbr' }, h('h4', null, ad, h('small', null, ' ' + tt`${xs.length} borsa`)), h('div', { class: 'dbg' }, xs.map(b => h('a', { class: 'bo', 'data-b': b.id, 'data-r': b.renk, href: href(b.cmd), onclick: e => { e.preventDefault(); bk.open(b.cmd, { split: e.metaKey || e.ctrlKey }); },
      'aria-label': tt`${b.ad}: ${soz(b)}, son kapanış ${b.gun ? F.short(b.gun) : tt('yok')}`, 'data-tip': cumle(`${b.ad}: ${soz(b)}`, b.neden, b.n ? tt`${F.num(b.n, 0)} hisse, son kapanış ${b.gun ? F.dayLong(b.gun) : tt('yok')}` : '', b.oran != null ? tt`Hisselerin %${F.num(b.oran * 100, 0)} kadarının fiyatı son kapanıştan sonra alındı` : '', b.yok ? tt`${F.num(b.yok, 0)} hissenin fiyatını kaynaklar vermiyor` : '', b.at ? tt`Son alım ${F.dt(b.at)}` : '') },
      isik(b), h('b', null, b.ad), h('span', null, b.gun ? F.short(b.gun) : '–'), h('span', { class: 'mute' }, b.oran != null ? F.pct(b.oran * 100, 0) : '')))))));
    tur ? tur() : tur = rove(bg, '.bo');
    if (odak) { const e = bg.querySelector(`[data-b="${odak}"]`); if (e) { bg.querySelectorAll('.bo').forEach(x => { x.tabIndex = -1; }); e.tabIndex = 0; e.focus(); } }
  }

  // -- bütünü: ilk çizimde kurulur, sonra yalnız değişen yazılır --
  function tablo() {
    const g = new Map(); for (const r of v.satir) g.set(r.grup, [...(g.get(r.grup) || []), r]);
    if (!dolu) {
      dolu = true;
      tb.append(h('thead', null, h('tr', null, ['', tt('Denetim'), tt('Son alım'), tt('Eldeki veri'), tt('Sıradaki'), tt('Son 48 saat'), ''].map((x, i) => h('th', { class: 'ns l', scope: 'col', 'data-tip': i === 5 ? tt('Her çubuk bir saat. Kısa çubuk alındı, uzadıkça sorun: orta boy aksadı, tam boy alınamadı.') : i === 3 ? tt('Verinin ait olduğu gün ya da kapsamı') : null }, x)))));
      for (const [ad, rs] of g) { const b = h('tbody', { 'data-g': ad }, h('tr', { class: 'dgr' }, h('th', { colspan: 7, scope: 'rowgroup' }, ad, h('small')))); tb.append(b); for (const r of rs) b.append(yeni(r).tr); if (ad === tt('Dünya borsaları')) b.append(h('tr', { class: 'dbt' }, h('td', { colspan: 7 }, bg))); }
    }
    for (const [ad, rs] of g) {
      const b = tb.querySelector(`[data-g="${ad}"]`), xs = ad === tt('Dünya borsaları') ? [...rs, ...v.borsa] : rs, k = SAY.map(q => [soz(q), xs.filter(x => soz(x) === soz(q)).length]).filter(([, n]) => n);
      if (b) degis(b.querySelector('small'), k.length === 1 && k[0][0] === SOZ.yesil ? tt` ${xs.length} denetimin hepsi çalışıyor` : ' ' + k.map(([r, n]) => `${n} ${r}`).join(', '));
      for (const r of rs) ciz(r);
    }
    borsa();
    const i = v.serit.ilk;
    degis(lej, tt('Şerit: her çubuk bir saattir, en sağdaki içinde bulunulan saat. Kısa yeşil çubuk alındı, orta boy sarı aksadı, tam boy kırmızı alınamadı; alçak gri çizgi o saatte denenmedi ya da program kapalıydı demektir.') + (i && i > v.serit.bas ? ' ' + tt`Kayıt ${F.dt(i * 3600)} saatinde başladı.` : '') + (v.mod === 'kapali' || v.mod === 'cevrimdisi' ? ' ' + tt('Bu pencere veri toplamıyor; ışıklar toplamanın sürdüğü son ana göre hesaplanır.') : ''));
  }
  function goster(x) { v = x; fark = x.simdi - Date.now() / 1000; hukum(); sorunlar(); tablo(); }

  // -- canlı: olay gelince en sık üç saniyede bir, olay yoksa yirmi saniyede bir --
  let ist = 0;
  const gorunur = () => !document.hidden && bk.app.ws.visible().includes(bk.panel);
  async function al() {
    if (ist || !gorunur()) return;
    ist = 1; son = Date.now();
    try { const d = await get('fn/DURUM', { g: 'ozet' }), x = d.blocks?.find(b => b.mod === 'durum')?.data; if (x && root.isConnected) { kopuk = false; goster(x); } } catch (e) { if (!e.status) { kopuk = true; hukum(); } } finally { ist = 0; }
  }
  const kur = debounce(al, 250), yenile = ms => { clearTimeout(yenile.t); yenile.t = setTimeout(() => { son = 0; kur(); }, ms); };
  const olay = () => { const x = 3000 - (Date.now() - son); if (x <= 0) kur(); else { clearTimeout(olay.t); olay.t = setTimeout(kur, x); } };
  const birak = ['health', 'eod', 'snap', 'user'].map(t => on(t, olay));
  birak.push(on('job', d => {
    if (d.name === 'durum' && !d.done && v.dene.surer) { v.dene.i = Math.round((d.p || 0) * v.dene.n); v.dene.ad = d.note || ''; hukum(); }
    else if (d.done || d.name === 'durum') olay();
  }), on('link', d => { if (d.up) { yenile(200); } else { kopuk = true; hukum(); } }));
  const t1 = setInterval(() => { if (Date.now() - son > 19000) kur(); else if (gorunur()) for (const q of satir.values()) ciz(q.r); }, 10000), gz = () => { if (!document.hidden) olay(); };
  document.addEventListener('visibilitychange', gz);
  goster(data);
  return { update: x => goster(x), destroy() { birak.forEach(f => f()); clearInterval(t1); clearTimeout(yenile.t); clearTimeout(olay.t); document.removeEventListener('visibilitychange', gz); tip.hide(); } };
}
