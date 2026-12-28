// Portföyün başı: örnek portföy bandı, hüküm cümleleri ve “kaç ayrı varlık” şeridi; dosya bırakma alanı.
// data: {bant: {id, liste: [[kimlik, ad]…], s}, hukum: [{id, n: cümle, tip, cmd, l: açılan ekran}], ayri: {n, e, b, cmd, e_cmd}, dosya: {pf, s: açıklama}}
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act, emit, tell } from '../core/net.js';
import { toast } from '../ui/toast.js';
import { link } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

export function mount(el, data, bk) {
  el.classList.add('cz');
  const draw = d => {
    clear(el);
    if (d.bant) el.append(bant(d.bant, bk));
    if (d.dosya) el.append(h('div', { class: 'cz-y' }, birak(d.dosya, bk), h('p', null, d.dosya.s)));
    if (d.hukum?.length || d.ayri) el.append(h('div', { class: 'cz-u' + (d.ayri ? ' iki' : '') }, d.hukum?.length ? hukum(d.hukum, bk) : null, d.ayri ? ayri(d.ayri, bk) : null));
  };
  draw(data);
  return { update: draw };
}

// Cümlenin sayıları gözle bulunsun: parası, yüzdesi ya da ondalığı olanlar koyu yazılır. “S&P 500”deki gibi addaki sayı ve “20 günde bir” sade kalır.
const SAYI = /([+−-]?[$€£¥₹₩]\d[\d.,]*\d|[+−-]?%\d(?:[\d.,]*\d)?|[+−-]?\d(?:[\d.,]*\d)?(?:%|\s(?:TL|TRY|\$|€|£|¥|₹|₩|gr altın))|\d+[.,]\d+)/g;
const vurgu = t => String(t).split(SAYI).map((x, i) => i % 2 ? h('b', null, F.bitis(x)) : x);

const hukum = (xs, bk) => h('ol', { class: 'cz-h', 'aria-label': tt('Portföyün özeti') }, xs.map(x =>
  h('li', { 'data-tip': x.tip }, h('p', null, vurgu(x.n)), link(bk, x.cmd, x.l + ' ›', 'cz-g'))));

// Kâğıt üstünde kaç varlık var, ağırlıklara bakınca kaç, birlikte harekete bakınca kaç.
function ayri(a, bk) {
  const sat = (ad, v, cmd, tip, c) => h('div', { class: 'cz-s', 'data-tip': tip }, h('span', null, cmd ? link(bk, cmd, ad) : ad), h('i', null, h('u', { class: c, style: { width: Math.max(2, Math.min(100, v / a.n * 100)) + '%' } })), h('b', null, F.num(v, Number.isInteger(v) ? 0 : 1)));
  return h('section', { class: 'cz-a', 'aria-label': tt('Aslında kaç ayrı varlık var') }, h('h4', null, tt('Aslında kaç ayrı varlık var')),
    sat(tt('Elindeki'), a.n, '', tt('Portföydeki varlık sayısı'), 'k0'),
    sat(tt('Ağırlığa göre'), a.e, a.e_cmd, tt('Etkin varlık sayısı: para birkaç varlıkta toplandıkça küçülür. Birlikte hareketi görmez.'), 'k1'),
    a.b ? sat(tt('Birlikte harekete göre'), a.b, a.cmd, tt('Bağımsız varlık karşılığı: varlıklar aynı günlerde yükselip düştükçe küçülür. Kötü günde seni koruyan sayı budur.'), 'k2') : null,
    h('p', null, a.b ? tt('Para dağılmış olabilir, ama hepsi aynı gün düşüyorsa tek varlık gibi davranır.') : tt('Birlikte hareket için ortak fiyat geçmişi yetmiyor.')));
}

function bant(b, bk) {
  return h('div', { class: 'cz-b' },
    h('div', { class: 'cz-t' }, h('b', null, tt('Bu bir örnek portföy')), h('span', null, b.s)),
    h('div', { class: 'cz-o', role: 'group', 'aria-label': tt('Örnekler') }, b.liste.map(([i, n]) => h('button', { type: 'button', class: 'bt', 'aria-pressed': String(i === b.id), onclick: () => bk.open(`PORT pf=${i}`) }, n))),
    h('div', { class: 'cz-k' }, h('span', null, tt('Kendininkini görmek için:')), birak({}, bk), h('button', { type: 'button', class: 'bt', onclick: () => bk.open('ISL v=c') }, tt('Tablonu yapıştır')), h('button', { type: 'button', class: 'bt', onclick: () => bk.open('ISL') }, tt('Tek tek işlem ekle'))));
}

// Dosya yalnız bu bilgisayardaki programa gider. Bırakma bütün alanda çalışır; tıklayınca dosya seçtirir.
const EN_BUYUK = 5 << 20;
function birak(d, bk) {
  const kutu = h('input', { type: 'file', accept: '.csv,.txt,.tsv,.xlsx,.xls', hidden: true, onchange: () => { if (kutu.files[0]) oku(kutu.files[0]); kutu.value = ''; } });
  const dug = h('button', { type: 'button', class: 'bt go cz-d', 'data-tip': tt('Aracı kurumunun işlem dökümü: CSV ya da Excel. Dosya bilgisayarından çıkmaz; kaydetmeden önce satır satır gösterilir.'), onclick: () => kutu.click() }, tt('Dosyanı bırak ya da seç'), kutu);
  let n = 0;
  const hedef = () => dug.closest('.pb') || dug;
  const ic = (e, on) => { if (![...e.dataTransfer?.types || []].includes('Files')) return; e.preventDefault(); n += on; hedef().classList.toggle('cz-ust', n > 0); };
  requestAnimationFrame(() => {
    const p = hedef(); if (p.dataset.birak) return;                          // aynı panelde ikinci düğme varsa bir kez bağlanır
    p.dataset.birak = 1;
    p.addEventListener('dragenter', e => ic(e, 1)); p.addEventListener('dragleave', e => ic(e, -1)); p.addEventListener('dragover', e => ic(e, 0));
    p.addEventListener('drop', e => { const f = e.dataTransfer?.files?.[0]; n = 0; p.classList.remove('cz-ust'); if (f && p.querySelector('.cz-d')) { e.preventDefault(); oku(f); } });
  });
  async function oku(f) {
    if (f.size > EN_BUYUK) return toast(tt('Dosya çok büyük: en çok 5 MB'), 'bad');
    dug.disabled = true;
    try {
      const u = new Uint8Array(await f.arrayBuffer()); let s = '';
      for (let i = 0; i < u.length; i += 32768) s += String.fromCharCode(...u.subarray(i, i + 32768));
      const r = await act('tx_file', { ad: f.name, b64: btoa(s), pf: d.pf ?? '' });
      if (r.msg) toast(r.msg, 'good');
      emit('user', { action: 'tx_file' });
      if (r.open) bk.open(r.open);
    } catch (e) { toast(tell(e), 'bad'); } finally { dug.disabled = false; }
  }
  return dug;
}
