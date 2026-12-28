// Veri kaynakları: hangi siteye gidiliyor, koşulu ne diyor, açık mı. İki yerde kullanılır: ilk açılışın "Veriler nereden gelsin?" adımı (secim) ve AYAR veri kaynakları (liste).
// satır: {k: kod, n: ad, ne: ne verir, y: yedeği, renk: yesil | sari | kirmizi, oz: koşulun tek cümlelik özeti, url: koşul sayfası, gun: okunduğu gün, acik: yeni kurulumda açık mı, yok: bağlantısı bu pakette yok} (bt/fn/_kaynaksec.py)
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act, tell } from '../core/net.js';
import { toast } from './toast.js';
import { tt } from '../core/dil.js';

const RENK = { yesil: ['●', tt('Koşulu programla okumaya izin veriyor')], sari: ['▲', tt('Koşulu belirsiz ya da yalnız kişisel kullanıma izin veriyor')], kirmizi: ['■', tt('Koşulu programla okumayı yasaklıyor')] };
const isik = q => h('i', { class: 'kyr', 'data-r': q.renk, role: 'img', 'aria-label': RENK[q.renk][1], 'data-tip': RENK[q.renk][1] }, RENK[q.renk][0]);
const kosul = q => q.url ? h('a', { href: q.url, target: '_blank', rel: 'noopener noreferrer', 'aria-label': tt`${q.n}: koşulu` }, tt('koşulu')) : h('span', { class: 'mute' }, tt('koşul sayfası yok'));

// Tek kaynak. degis(kod, açık mı)
function satir(q, off, degis, { ne = true } = {}) {
  return h('li', { class: 'kys' + (q.yok ? ' yok' : '') }, h('label', null, h('input', { type: 'checkbox', 'data-k': 'kapali:' + q.k, checked: !q.yok && !off.has(q.k), disabled: q.yok, onchange: e => degis(q.k, e.target.checked) }), isik(q), h('b', null, q.n)),
    h('div', null, ne ? h('span', null, q.ne) : null, h('small', null, q.yok ? h('em', null, tt('Bu sürümde yok.') + ' ') : null, q.oz, ' ', kosul(q), q.y && ne ? ' · ' + tt`Yedeği: ${q.y}` : null)));
}
const haber = q => q.k.startsWith('haber.');

// AYAR'daki liste: rengine göre üç bölüm, haber siteleri kendi içinde
export function liste(rows, off, degis) {
  const o = new Set(off), gun = Math.max(0, ...rows.map(q => q.gun || 0));
  return [['yesil', tt('Koşulu izin verenler')], ['sari', tt('Koşulu belirsiz ya da kişisel kullanımla sınırlı olanlar')], ['kirmizi', tt('Koşulu programla okumayı yasaklayanlar')]].map(([r, ad]) => {
    const xs = rows.filter(q => q.renk === r); if (!xs.length) return null;
    return h('fieldset', { class: 'kyg' }, h('legend', null, h('i', { class: 'kyr', 'data-r': r, 'aria-hidden': 'true' }, RENK[r][0]), ad), h('ul', null, [...xs.filter(q => !haber(q)), ...xs.filter(haber)].map(q => satir(q, o, degis))));
  }).concat(gun ? h('p', null, tt`Koşullar en son ${F.date(gun)} günü okundu. Bu özetler hukuki görüş değildir; bağlayıcı olan sitenin kendi metnidir.`) : null);
}

// Hisse fiyatlarını getiren siteler: tek anahtar. Kaynağı kapalı kurulum hisse ekranlarını boş açar; bu yüzden hem ilk açılışta hem AYAR'da en üstte durur.
export const FIYAT = ['cnbc', 'yahoo', 'nasdaq'];
export function fiyatAnahtari(rows, off, degis) {
  const ks = rows.filter(q => FIYAT.includes(q.k) && !q.yok); if (!ks.length) return null;
  const i = h('input', { type: 'checkbox', 'data-k': 'fiyat', onchange: e => degis(ks.map(q => q.k), e.target.checked) }), n = ks.filter(q => !off.has(q.k)).length;
  i.checked = n === ks.length; i.indeterminate = n > 0 && n < ks.length;
  return h('div', { class: 'kyt' }, h('label', null, i, h('b', null, tt('ABD ve dünya hisse fiyatları')), h('span', { class: 'mute' }, ks.map(q => q.n).join(', '))),
    h('p', null, tt('Kapalı gelir, çünkü bu sitelerin koşulları programla okumayı kısıtlıyor. Açarsan bilgisayarın onlara doğrudan bağlanır; koşullarına uymak senin sorumluluğundadır. Kapalıyken hisse ekranlarının çoğu boş kalır.')),
    h('p', { class: 'mute' }, tt('Koşullar:') + ' ', ks.map((q, j) => [j ? ' · ' : '', q.url ? h('a', { href: q.url, target: '_blank', rel: 'noopener noreferrer' }, q.n) : q.n])));
}

// İlk açılışın adımı. D: {kaynak: satırlar, kapali: [kod], yeni: ilk kez mi}. bitti(): seçim saklandı.
export function secim(el, D, { bitti } = {}) {
  const var_ = D.kaynak.filter(q => !q.yok), acik = var_.filter(q => q.acik), kisitli = var_.filter(q => !q.acik && !FIYAT.includes(q.k)), off = new Set(D.kapali), hata = h('div', { class: 'fe', role: 'alert', hidden: true });
  const cevir = (ks, on) => { for (const k of ks) on ? off.delete(k) : off.add(k); ciz(); }, degis = (k, on) => cevir([k], on);
  const govde = h('div'); let acikListe = false;
  function ciz() {
    const n = acik.filter(q => !off.has(q.k)).length, odak = govde.contains(document.activeElement) && document.activeElement.dataset.k;
    const t = h('input', { type: 'checkbox', 'data-k': 'acik', onchange: e => cevir(acik.map(q => q.k), e.target.checked) }); t.checked = n === acik.length; t.indeterminate = n > 0 && n < acik.length;
    const bol = (ad, xs) => xs.length ? h('fieldset', { class: 'kyg' }, h('legend', null, ad), h('ul', null, [...xs.filter(q => !haber(q)), ...xs.filter(haber)].map(q => satir(q, off, degis)))) : null;
    clear(govde).append(...[
      h('div', { class: 'kyt' }, h('label', null, t, h('b', null, tt('Resmî kurumlar ve açık kaynaklar')), h('span', { class: 'mute' }, tt`${n} / ${acik.length} açık`)), h('p', null, tt('SEC, merkez bankaları, istatistik kurumları, kripto borsaları, haber başlıkları.'))),
      fiyatAnahtari(var_, off, cevir),
      h('details', { open: acikListe, ontoggle: e => { acikListe = e.target.open; } }, h('summary', null, tt('Bütün kaynakları tek tek seç')), bol(tt('Resmî ve açık'), acik), bol(tt('Kısıtlı: koşulunu okuyup kendin aç'), kisitli))].filter(Boolean));
    if (odak) govde.querySelector(`[data-k="${odak}"]`)?.focus({ preventScroll: true });
  }
  // SEC adresini bildirmeyen programı zaman zaman geri çevirir; boş bırakılabilir, ABD ekranı reddedilince yeniden sorar
  const posta = D.sec ? h('input', { class: 'in', type: 'email', placeholder: 'name@example.com', autocomplete: 'email', 'data-k': 'sec_ad', 'aria-label': tt('SEC için e-posta adresin') }) : null;
  const go = h('button', { class: 'bt go', type: 'button', onclick: async () => {
    go.disabled = true; hata.hidden = true;
    try { await act('kaynaksec', { kapat: [...off], ...(posta?.value.trim() ? { sec_ad: posta.value.trim() } : {}) }); if (!D.yeni) toast(tt('Seçimin saklandı; veriler inmeye başlıyor.'), 'good'); bitti?.(); } catch (e) { hata.textContent = tell(e); hata.hidden = false; go.disabled = false; }
  } }, tt('Başla'));
  el.classList.add('kyk'); el.setAttribute('role', 'region'); el.setAttribute('aria-label', tt('Veriler nereden gelsin?'));
  clear(el).append(h('b', { class: 'kyb' }, tt('Veriler nereden gelsin?')),
    h('p', null, D.yeni ? tt('Program veri dağıtmaz: seçtiğin sitelere senin bilgisayarın bağlanır ve inen veri yalnız sende kalır. “Başla” diyene kadar hiçbir istek gitmez.')
      : tt('Kaynakların koşulları ya da bu metin değişti. Eski seçimin sürüyor; bir kez daha bakıp onayla.')),
    govde, posta ? h('div', { class: 'kyt' }, h('label', null, h('b', null, tt('SEC için e-posta adresin')), h('span', { class: 'mute' }, tt('isteğe bağlı')), posta), h('p', null, tt('ABD\'nin sermaye piyasası kurumu, belgelerini okuyan programlardan bir iletişim adresi ister ve vermeyeni geri çevirebilir. Adresin bu bilgisayarda durur, yalnız sec.gov\'a gider.'))) : null,
    hata, h('div', { class: 'kyd' }, go),
    h('p', { class: 'mute' }, tt('Seçimini sonra `AYAR veri kaynakları` ekranından değiştirebilirsin. Veriler gecikmeli ya da hatalı olabilir; hiçbir şey yatırım tavsiyesi değildir.').split('`').map((x, i) => i % 2 ? h('code', null, x.replace(/^AYAR(?= )/, window.bt?.fns.get('AYAR')?.kod || 'AYAR')) : x)));
  ciz();
}
