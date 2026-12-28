// AYAR ekranı. Her denetim değiştiği anda uygulanır ve saklanır; kaydet düğmesi yoktur. Değerler app.settings'ten okunur, listelerin adları sunucudan (data) gelir.
import { h, clear, icon, IC } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act, get, tell } from '../core/net.js';
import { calm, pressed } from '../ui/bas.js';
import { render } from '../ui/blocks.js';
import { codes, keyName, sketch } from '../ui/duzen.js';
import { moved, sortable } from '../ui/sirala.js';
import { fiyatAnahtari, liste as kaynaklar } from '../ui/kaynaksec.js';
import { ask } from '../ui/soru.js';
import { accentHex, bulk, look, readable, save, worst } from '../ui/tercih.js';
import { toast } from '../ui/toast.js';
import { tt } from '../core/dil.js';
import { bildir, dilim, dilimler } from '../core/saat.js';
import { paylas, paylasNotu } from './baglan.js';

const UP = 'M4 10l4-4 4 4', DOWN = 'M4 6l4 4 4-4';
let uid = 0;

export function mount(root, data, bk) {
  const A = bk.app, me = 'ay' + ++uid + '-';
  let D = data, err = null, undo = null, timer = 0, late = 0, last = null, wrong = null, gone = false;
  const TEXT = 'input:not([type=checkbox],[type=color],[type=file])', done = h('i', { class: 'ayd good', role: 'status' });
  root.style.removeProperty('display');
  const S = () => A.settings, say = c => A.cmd._say(c), rowOf = (xs, c) => (xs || []).find(x => x.c === c) || { c, n: say(c), d: '' };

  // -- kayıt --
  const flash = t => { done.textContent = t; clearTimeout(timer); timer = setTimeout(() => { done.textContent = ''; }, 2500); };
  root.addEventListener('change', e => { last = e.target.matches(TEXT) ? [e.target.dataset.k, e.target.value] : null; }, true);
  // at: hatanın yazılacağı denetim. Başarılıysa true döner. Kabul edilmeyen metin kutuda durur ki düzeltilebilsin.
  // Çizim bir sonraki tura kalır: Tab ile çıkılan kutunun ardından odak önce yeni yerine geçsin
  async function set(p, at) {
    const mine = last; err = undo = wrong = last = null; const q = save(A, p); clearTimeout(late); late = setTimeout(draw);
    try { const { old } = await q; undo = Object.keys(old).some(k => k !== 'port' && k !== 'lan') ? old : null; draw(); flash(tt('Kaydedildi')); return true; } catch (e) { wrong = mine; err = { at, t: tell(e) }; draw(); return false; }
  }
  const all = async (name, body) => { err = wrong = null; try { const r = await bulk(A, name, body); undo = Object.keys(r.old || {}).length ? r.old : null; if (r.msg) toast(r.msg, 'good'); draw(); return true; } catch (e) { toast(tell(e), 'bad'); return false; } };

  // -- denetimler. data-k: ekran yeniden çizilince odağın ve yazılanın geri konacağı ad --
  const box = (label, c, o = {}) => h('div', { class: 'ays' }, o.k ? h('label', { for: me + o.k }, label) : h('div', null, label), h('div', null, c, o.note ? h('small', null, o.note) : null, fault(o.at || o.k)));
  const fault = k => err && err.at === k ? h('div', { class: 'fe', role: 'alert' }, err.t) : null;
  const group = (title, ...xs) => h('section', { class: 'bk' }, title ? h('h3', null, title) : null, xs);
  const pick = (k, label, ops, note) => box(label, h('select', { class: 'in', id: me + k, 'data-k': k, onchange: e => set({ [k]: e.target.value }, k) }, ops.map(([v, l]) => h('option', { value: v, selected: String(S()[k]) === String(v) }, l))), { k, note });
  const segs = (k, label, ops, note) => box(label, h('div', { class: 'seg', role: 'group', 'aria-label': label }, ops.map(([v, l]) => h('button', { type: 'button', 'data-k': k + ':' + v, 'aria-pressed': String(String(S()[k]) === v), onclick: () => set({ [k]: v }, k) }, l))), { at: k, note });
  const check = (k, label, note) => h('div', { class: 'ays ck' }, h('div', null, h('label', null, h('input', { type: 'checkbox', 'data-k': k, checked: !!S()[k], onchange: e => set({ [k]: e.target.checked }, k) }), label), note ? h('small', null, note) : null, fault(k)));
  const write = (k, label, o = {}) => { const v = S()[k]; return box(label, h('input', { class: 'in', id: me + k, 'data-k': k, type: o.pass ? 'password' : 'text', inputmode: o.num ? 'decimal' : null, value: o.show ?? (typeof v === 'number' ? F.plain(v) : v), spellcheck: 'false', autocomplete: 'off', style: { width: (o.w || 110) + 'px' }, onchange: e => set({ [k]: o.num ? F.yolla(e.target.value) : e.target.value.trim() }, k) }), { k, note: o.note }); };
  const btn = (k, label, f, o = {}) => h('button', { class: 'bt ' + (o.c || ''), type: 'button', 'data-k': k, disabled: o.off, onclick: f }, label);
  const ib = (k, tip, path, f, off) => h('button', { class: 'ib', type: 'button', 'data-k': k, disabled: off, 'aria-label': tip, 'data-tip': tip, onclick: f }, icon(path));

  // Sıralı liste: sürükle, ↑ ↓ düğmeleri, çıkar. rows: [{c, n, d}]; body(satır, sıra): satırın ortasındaki parçalar; put(yeni liste sırası: eski yerler)
  function list(k, rows, put, body, more) {
    const n = rows.length, go = i => j => put(moved(rows.map((_, x) => x), i, j));
    const ol = h('ol', { class: 'lst' }, rows.map((r, i) => h('li', { class: more ? 'cok' : null }, h('span', { class: 'tut', 'aria-hidden': 'true', 'data-tip': tt('Sürükleyerek sırala') }, '⠿'), h('span', { class: 'no' }, i + 1), body ? body(r, i) : [h('b', null, r.n), h('span', { class: 'ac1' }, r.d)], more?.(r, i),
      ib(`${k}:${r.c}:yukari`, tt`${r.n}: yukarı al`, UP, () => go(i)(i - 1), !i), ib(`${k}:${r.c}:asagi`, tt`${r.n}: aşağı al`, DOWN, () => go(i)(i + 1), i === n - 1), ib(`${k}:${r.c}:cikar`, tt`${r.n}: çıkar`, IC.close, () => put(rows.map((_, x) => x).filter(x => x !== i))))));
    if (n > 1) sortable(ol, 'li', { grip: '.tut', done: (a, b) => go(a)(b) });
    return n ? ol : null;
  }
  // Ekleme satırı. sym: sembol önerisi açılır; değilse komut yazılır
  function adder(k, hint, add, sym) {
    const dl = sym ? h('datalist', { id: me + k + 'dl' }) : null; let last = '', seq = 0;
    const i = h('input', { class: 'in', 'data-k': k + ':yeni', placeholder: hint, 'aria-label': hint, spellcheck: 'false', autocomplete: 'off', list: sym ? me + k + 'dl' : null });
    if (sym) i.addEventListener('input', () => { const q = i.value.trim(); if (q.length < 2 || q === last) return; last = q; const n = ++seq; get('search', { q, n: 10 }).then(r => { if (n === seq) clear(dl).append(...r.items.map(x => h('option', { value: x.sym }, `${x.code} · ${x.name}`))); }).catch(() => {}); });
    const send = async () => { const v = i.value.trim(); if (!v) return i.focus(); if (await add(v)) { const e = root.querySelector(`[data-k="${k}:yeni"]`); if (e) { e.value = ''; e.focus(); } } };
    i.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
    return h('div', null, h('div', { class: 'ekl' }, i, btn(k + ':ekle', tt('Ekle'), send), dl), fault(k));
  }
  // Sembol ya da komut listesi: değeri düz metin listesi olan ayar
  const texts = (k, rows, hint, sym, empty) => { const cur = () => S()[k] ?? rows.map(r => r.c), xs = cur().map(c => rowOf(rows, c)); return [list(k, xs, o => set({ [k]: o.map(i => xs[i].c) }, k)) || h('p', null, empty), adder(k, hint, v => set({ [k]: [...cur(), v] }, k), sym)]; };
  const link = (cmd, t) => h('button', { class: 'lnk', type: 'button', onclick: e => bk.open(cmd, { split: e.metaKey || e.ctrlKey }) }, t);

  // -- bölümler --
  function accent() {
    const v = S(), own = v.accent?.[0] === '#', hex = accentHex(v), now = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim(), low = own ? worst(v.accent) : 9;
    const b = (id, name, c) => h('button', { type: 'button', 'data-k': 'accent:' + id, 'aria-pressed': String(v.accent === id), onclick: () => set({ accent: id }, 'accent') }, h('i', { style: { background: c } }), name);
    const c = h('input', { type: 'color', 'data-k': 'accent:own', 'aria-label': tt('Kendi rengin'), value: own ? v.accent : hex || (now.length === 7 ? now : '#ff9f1a'), oninput: e => look({ ...S(), accent: e.target.value }), onchange: e => set({ accent: e.target.value }, 'accent') });
    return box(tt('Vurgu rengi'), [h('div', { class: 'rnk', role: 'group', 'aria-label': tt('Vurgu rengi') }, b('', tt('Temanın rengi'), v.accent ? { klasik: '#ff9f1a', gece: '#7fb4ff', acik: '#a65300' }[v.theme] : now), Object.entries(v.accents || {}).map(([id, x]) => b(id, x[0], x[v.theme === 'acik' ? 2 : 1])), h('label', { class: own ? 'on' : '' }, c, tt('Kendi rengin'))),
      own && low < 4.5 ? h('div', { class: 'warn', role: 'status', style: { 'margin-top': '5px' } }, tt`Bu renk seçili temanın zemininde ${F.num(low, 1)}:1 kontrast veriyor. Yazının rahat okunması için en az 4,5:1 gerekir. `, btn('accent:okunur', tt('Okunur tonunu kullan'), () => set({ accent: readable(v.accent, v) }, 'accent'))) : null],
      { at: 'accent', note: own && low >= 4.5 ? tt`Kontrast ${F.num(low, 1)}:1, yazı için yeterli.` : tt('Başlıklar, seçili düğmeler ve komut satırı bu rengi kullanır. Hazır renkler her temada okunur olacak biçimde ayarlandı.') });
  }
  // Saat dilimi: seçilen dilimin saat değişikliklerini tarayıcı hesaplar, sunucuya önce o gider
  function saat() {
    const z = S().saat || '', adi = x => x.replace(/^[^/]*\//, '').replaceAll('_', ' '), gr = new Map();
    for (const x of new Set([...dilimler(), ...(z && z !== 'borsa' ? [z] : [])])) { const g = x.includes('/') ? x.split('/')[0] : 'UTC'; if (!gr.has(g)) gr.set(g, []); gr.get(g).push(x); }
    const sec = async v => { if (v && v !== 'borsa') try { await bildir(v); } catch (e) { err = { at: 'saat', t: tell(e) }; return draw(); } set({ saat: v }, 'saat'); };
    return box(tt('Ekrandaki saatler'), h('select', { class: 'in', id: me + 'saat', 'data-k': 'saat', onchange: e => sec(e.target.value) }, h('option', { value: '', selected: !z }, tt`Bu cihazın saati (${adi(dilim()) || '?'})`), h('option', { value: 'borsa', selected: z === 'borsa' }, tt`Ülkendeki borsanın saati (${S().ev?.ad || ''})`),
      [...gr].map(([g, xs]) => h('optgroup', { label: g }, xs.map(x => h('option', { value: x, selected: x === z }, adi(x)))))), { k: 'saat', note: tt`Şu an ${F.yer()} saati yazılıyor: üst çubuk, seanslar, takvim, haberler, gün içi grafik ve alarmlar. Metinde “borsanın saatiyle” denen saatler değişmez.` });
  }
  const V = {
    gorunum: () => [group(tt('Dil ve saat'), pick('lang', tt('Arayüz dili'), D.ops.lang, tt('Yazılar, sayı ve tarih biçimi buna göre değişir; sayfa yenilenir. KAP bildirimleri ve haberler kaynağın dilinde kalır.')), saat()), group(tt('Tema ve renkler'), pick('theme', tt('Tema'), D.ops.theme), accent(), pick('colors', tt('Artış ve azalış renkleri'), D.ops.colors, tt('Tablo, grafik, harita ve üst şerit aynı ayarı kullanır. Doğu Asya düzeninde de hata iletileri kırmızı kalır.')), pick('font', tt('Yazı boyu'), D.ops.font), segs('density', tt('Satır sıklığı'), D.ops.density)),
      h('div', { class: 'onz' }, group(tt('Örnek'), h('table', null, h('thead', null, h('tr', null, h('th', { class: 'l ns' }, tt('Ad')), h('th', { class: 'ns' }, tt('Son')), h('th', { class: 'ns' }, tt('Değişim')))), h('tbody', null, (D.ornek || []).map(q => h('tr', null, h('td', { class: 'l' }, q.n), h('td', null, F.px(q.px, q.dec)), h('td', { class: F.tone(q.pct, 'pct') }, F.pct(q.pct, 2, true)))))))),
      group(tt('Ekran sekmeleri'), check('tabs', tt('Her ekranın üstünde bağlı ekranları göster'), tt('Özet, grafik, tablolar, temettü… tek tıkla değişir, sembol ve borsa taşınır. Küçük panelde satır kendiliğinden gizlenir. Kapatırsan bütün ekranlar başlıktaki koda basınca açılan menüde durur.'))),
      group(tt('Yorumlar'), check('yorum', tt('Ekranlarda yorum cümleleri göster'), tt('Kapalıyken program yalnız veriyi gösterir. Açınca özet, değerleme ve karne ekranlarının tepesine sabit eşikli kurallardan çıkan kısa cümleler gelir. Yatırım tavsiyesi değildir.'))),
      group(tt('Sütunlarını değiştirdiğin tablolar'), Object.keys(S().cols || {}).length ? h('ul', { class: 'lst' }, (D.cols || []).filter(x => S().cols[x.k]).map(x => h('li', null, h('b', null, x.t || x.f || x.fn), h('span', { class: 'ac1' }, [x.fn, x.h ? tt`${x.h} sütun gizli` : tt('yalnız sırası değişti')].join(' · ')), btn('cols:' + x.k, tt('Varsayılana dön'), () => set({ cols: { [x.k]: null } }, 'cols')))))
        : h('p', null, tt('Daha hiçbir tabloyu değiştirmedin. Tablonun başlığındaki “Sütunlar” düğmesi sütunları gizler ve sıralar.')))],
    ana: () => [group(tt('Program açılınca'), segs('start', tt('Gelecek ekran'), D.ops.start, tt('Sayfayı yenilemek eldeki düzeni değiştirmez; bu seçim programı yeni açtığında geçerlidir.')),
        S().start === 'ekran' ? box(tt('Ekranlar'), texts('start_cmds', D.cmds, tt('Komut yaz: MON, THYAO GP'), false, ''), { note: tt('Birden çok ekran “Açılış” adlı sekmede yan yana açılır; son bıraktığın sekmeler de durur.') }) : null,
        S().start === 'duzen' ? box(tt('Düzen'), [h('select', { class: 'in', id: me + 'start_layout', 'data-k': 'start_layout', onchange: e => set({ start_layout: e.target.value }, 'start_layout') }, h('option', { value: '' }, tt('seç…')), S().layouts.map(x => h('option', { value: x.n, selected: x.n === S().start_layout }, x.n))), ' ', link('AYAR düzenler', tt('Düzenleri yönet'))], { k: 'start_layout', note: S().start_layout ? null : tt('Seçene kadar son bıraktığın düzen açılır.') }) : null,
        box(tt('Ana ekran düğmesi'), h('input', { class: 'in', id: me + 'home', 'data-k': 'home', value: say(S().home), spellcheck: 'false', autocomplete: 'off', onchange: e => set({ home: e.target.value.trim() || 'TOP' }, 'home') }), { k: 'home', note: tt`Sol üstteki düğmenin açtığı ekran: ${D.home?.c === S().home ? D.home.d : ''}` })),
      group(tt('TOP ekranının üst kutuları'), texts('top_tiles', D.tiles, tt('Ekle: SPX, altın, THYAO/USDTRY'), true, tt('Hiç kutu yok; TOP doğrudan grafikle başlar.'))),
      group(tt('TOP ekranının bölümleri'), h('fieldset', { class: 'bgl' }, D.parts?.map(([k, n]) => h('label', null, h('input', { type: 'checkbox', 'data-k': 'top_hide:' + k, checked: !S().top_hide.includes(k), onchange: e => set({ top_hide: e.target.checked ? S().top_hide.filter(x => x !== k) : [...S().top_hide, k] }, 'top_hide') }), n))),
        h('p', null, tt('İşareti kaldırılan bölüm hiç hesaplanmaz, kalanlar yerini doldurur. TOP başka bir borsayla açıldığında o borsanın kendi blokları her zaman görünür.')), fault('top_hide'))],
    serit: () => [group(tt('Üst şerit'), check('ribbon_on', tt('Üst çubukta fiyatları göster')), segs('ribbon_speed', tt('Hareket'), D.ops.ribbon_speed, tt('Sabitken ekrana sığan kadarı görünür, sıra baştan başlar. Akarken hepsi sırayla geçer; üzerine gelince ya da Tab ile girince durur. Bilgisayarında “hareketi azalt” açıksa şerit akmaz. Telefonda şerit gösterilmez.'))),
      group(tt('Şeritteki semboller'), texts('ribbon', D.syms, tt('Ekle: SPX, altın, THYAO/USDTRY'), true, tt('Şeritte sembol yok.')))],
    borsa() {
      const on = (S().borsalar || '').split(',').filter(Boolean), rs = [...new Set((D.borsa || []).map(b => b.r))];
      return [group(tt('Ülken'), box(tt('Nerede yatırım yapıyorsun?'), h('select', { class: 'in', id: me + 'ulke', 'data-k': 'ulke', onchange: e => set({ ulke: e.target.value }, 'ulke') }, S().ulke ? null : h('option', { value: '', selected: true }, tt`Seçilmedi, şimdilik ${S().ev?.ad || ''}`),
          (D.borsa || []).filter(b => b.ev).sort((a, b) => F.cmp(a.u, b.u)).map(b => h('option', { value: b.id, selected: b.id === S().ulke }, b.u))), { k: 'ulke', note: tt('Ana ekranın kutuları, üst şerit, varsayılan borsa, portföyün parası, enflasyon, kıyas endeksi ve faiz buradan gelir. Ayrıca değiştirdiğin ayar kendi değerinde kalır.') })),
        group(tt('Varsayılan borsa'), box(tt('Borsa'), h('select', { class: 'in', id: me + 'pazar', 'data-k': 'pazar', onchange: e => set({ pazar: e.target.value }, 'pazar') }, rs.map(r => h('optgroup', { label: r }, D.borsa.filter(b => b.r === r).map(b => h('option', { value: b.id, selected: b.id === S().pazar }, `${b.u} · ${b.n}`))))), { k: 'pazar', note: tt('Borsa seçilebilen ekranlar (TOP, MOST, IMAP, EQS, SEKT…) bu borsayla açılır. Başka borsaya bakmak için komuta adını ekle: MOST ALMANYA.') })),
        group(tt`İzlediğin borsalar${on.length ? ` (${on.length})` : ''}`, h('p', { style: { margin: '0 0 8px' } }, tt('Seçtiklerinin kapanış fiyatları ve mali oranları ötekilerden önce iner; borsa listelerinde üstte ve ★ ile, TOP ekranındaki “Dünya borsaları” tablosunda hep durur. Seans içindeki fiyatlar, izlesen de izlemesen de, o borsanın bir ekranı açıkken yenilenir.')),
          rs.map(r => { const xs = D.borsa.filter(b => b.r === r && b.id !== 'TR'); return xs.length ? h('fieldset', { class: 'bgl' }, h('legend', null, r), xs.map(b => h('label', null, h('input', { type: 'checkbox', 'data-k': 'borsalar:' + b.id, checked: on.includes(b.id), onchange: e => set({ borsalar: e.target.checked ? [...on, b.id] : on.filter(x => x !== b.id) }, 'borsalar') }), b.u, h('span', null, b.n)))) : null; }), fault('borsalar'))];
    },
    kaynak() {
      const off = (S().kapali || '').split(' ').filter(Boolean);
      return [group(off.length ? tt`Veri kaynakları (${off.length} kapalı)` : tt('Veri kaynakları'), h('p', { style: { margin: '0 0 8px' } }, tt('İşaretini kaldırdığın kaynağa hiç istek gitmez. Yedeği olan verinin bir bölümü yedeğinden gelir; kalanı en son alındığı haliyle durur, yenilenmez. Yeniden açınca eksik kalan iner.') + ' ', link('DURUM', tt('Hangisi şu an çalışıyor?'))),
        fiyatAnahtari(D.kaynak || [], new Set(off), (ks, on) => set({ kapali: (on ? off.filter(x => !ks.includes(x)) : [...new Set([...off, ...ks])]).join(' ') }, 'kapali')), kaynaklar(D.kaynak || [], off, (k, on) => set({ kapali: (on ? off.filter(x => x !== k) : [...off, k]).join(' ') }, 'kapali')), fault('kapali')),
        group(tt('SEC için iletişim adresi'), write('sec_ad', tt('E-posta adresin'), { w: 240 }), h('p', null, tt('ABD\'nin sermaye piyasası kurumu (SEC), belgelerini okuyan programların bir e-posta adresi bildirmesini istiyor ve bildirmeyeni zaman zaman geri çeviriyor. Yazdığın adres yalnız sec.gov\'a gider, başka hiçbir yere gönderilmez. Boş bırakabilirsin.')))];
    },
    varsayilan: () => [group(tt('Grafik'), pick('gp_range', tt('Açılıştaki dönem'), D.ops.gp_range), pick('gp_type', tt('Çizim türü'), D.ops.gp_type), box(tt('Göstergeler'), [D.ind || tt('Programın seçimi: hacim, SMA 50 ve SMA 200'), ' '], { note: tt('Değiştirmek için bir grafikte göstergeleri seç, sonra gösterge menüsünden “Bu göstergeleri varsayılan yap” de.') })),
      group(tt('Portföy ve hesaplama'), pick('currency', tt('Portföy para birimi'), D.ops.currency), pick('risk_free', tt('Risksiz faiz'), D.ops.risk_free, tt('Sharpe gibi riske göre getiri ölçülerinde düşülen faiz.')), write('commission_bps', tt('Komisyon, baz puan'), { num: 1, note: tt('10 baz puan binde 1 demektir. Portföyde yeni işlemde ve strateji testinde başlangıç değeridir.') }), write('bond_tax', tt('Tahvil kuponunda stopaj, %'), { num: 1, note: tt('31.12.2026’ya dek alınan devlet tahvilinde 0.') })),
      group(tt('Veri ve bildirim'), write('quote_seconds', tt('Seansta kotasyon aralığı, sn'), { num: 1, note: tt('En az 60. Veri zaten 15 dakika gecikmelidir; daha sık istek bir şey kazandırmaz.') }), check('notify', tt('Alarm çalınca tarayıcı bildirimi göster'), tt('Yalnız terminal sekmesi arkadayken gelir; tarayıcının da izin vermiş olması gerekir.')))],
    favori() {
      const xs = S().favs || [], put = (favs, at = 'favs') => set({ favs }, at);
      return [group(tt('Favoriler'), h('p', { style: { margin: '0 0 8px' } }, tt('Üst çubuğun altında duran komutların. Bir ekranı eklemenin kısa yolu panel başlığındaki yıldızdır; açık olan seçimler (dönem, borsa, tür) de saklanır.')),
        list('favs', xs.map((f, i) => ({ ...rowOf(D.rows, f.c), c: f.c + '|' + JSON.stringify(f.p), i })), o => put(o.map(i => xs[i])),
          (r, i) => [h('input', { class: 'in', 'data-k': 'favs:' + r.c + ':ad', value: xs[i].n, placeholder: say(xs[i].c), 'aria-label': tt`${r.n}: görünen ad`, maxlength: 32, spellcheck: 'false', style: { width: '170px' }, onchange: e => put(xs.map((f, j) => j === i ? { ...f, n: e.target.value.trim() } : f)) }), h('b', null, r.n), h('span', { class: 'ac1' }, r.d)],
          (r, i) => btn('favs:' + r.c + ':ac', tt('Aç'), e => A.fav.open(xs[i], e))) || h('p', null, tt('Daha favorin yok. Favori olmadıkça şerit de görünmez.')),
        adder('favs', tt('Komut yaz: THYAO GP, MOST ALMANYA'), v => { if (xs.some(f => !Object.keys(f.p).length && F.fold(say(f.c)) === F.fold(v))) { err = { at: 'favs', t: tt('Bu komut zaten favorilerinde.') }; draw(); return false; } return put([...xs, { c: v, n: '', p: {} }]); }),
        xs.length ? h('p', null, tt('Şeritte klavyeyle: ← → gezinir, Shift+← → yerini değiştirir, Delete çıkarır, Enter açar.')) : null)];
    },
    kisayol() {
      const xs = S().keys || [], used = new Set(xs.map(x => x.k)), put = (keys, at) => set({ keys }, at), text = k => k.c.map(say).join('; ');
      // Yazılan metin kayıtlı komutla aynıysa onun açık hali gider: aynı kodlu iki sembol karışmasın
      const split = (t, old = []) => { const m = new Map(old.map(c => [say(c), c])); return t.split(/[;\n]/).map(x => x.trim()).filter(Boolean).map(x => m.get(x) || x); };
      const keySel = (id, v, f) => h('select', { class: 'in', 'data-k': id, 'aria-label': tt('Tuş'), onchange: f }, h('option', { value: '' }, tt('tuş yok')), (D.tus || []).filter(k => k === v || !used.has(k)).map(k => h('option', { value: k, selected: k === v }, keyName(k))));
      const add = async () => {
        const g = n => root.querySelector(`[data-k="yeni:${n}"]`), n = g('ad').value.trim(), c = split(g('komut').value);
        if (await put([...xs, { n, k: g('tus').value, c }], tt('yeni'))) for (const q of ['ad', 'komut', 'tus']) { const e = root.querySelector(`[data-k="yeni:${q}"]`); if (e) e.value = ''; }
      };
      const enter = e => { if (e.key === 'Enter') { e.preventDefault(); add(); } };
      return [group(tt('Kısayolların'), h('p', { style: { margin: '0 0 8px' } }, tt('Komut satırına adını yazınca ya da tuşuna basınca komutları açar. Tek komut etkin panelde, birden çoğu kısayolun adını taşıyan sekmede yan yana açılır. Komutları noktalı virgülle ayır.')),
        xs.map((k, i) => h('div', { class: 'kis1' }, h('div', { class: 'ekl' }, h('input', { class: 'in kisa', 'data-k': `keys:${i}:ad`, value: k.n, maxlength: 24, placeholder: tt('ad'), 'aria-label': tt('Kısayolun adı'), spellcheck: 'false', onchange: e => put(xs.map((x, j) => j === i ? { ...x, n: e.target.value.trim() } : x), 'keys:' + i) }),
          keySel(`keys:${i}:tus`, k.k, e => put(xs.map((x, j) => j === i ? { ...x, k: e.target.value } : x), 'keys:' + i)),
          h('input', { class: 'in uzun', 'data-k': `keys:${i}:komut`, value: text(k), 'aria-label': tt('Komutlar'), spellcheck: 'false', onchange: e => put(xs.map((x, j) => j === i ? { ...x, c: split(e.target.value, k.c) } : x), 'keys:' + i) }),
          btn(`keys:${i}:dene`, tt('Dene'), () => A.duzen.start(k)), btn(`keys:${i}:sil`, tt('Sil'), () => put(xs.filter((_, j) => j !== i), 'keys'))),
          h('small', { class: 'mute' }, (D.rows?.[i]?.c || []).map(x => x.d || x.n).join(' · ')), D.rows?.[i]?.w ? h('div', { class: 'warn' }, D.rows[i].w) : null, fault('keys:' + i))),
        xs.length ? null : h('p', { style: { margin: '0 0 8px' } }, tt('Daha kısayolun yok. Örnek: ad “sabah”, komutlar “TOP; GUN; MON; PORT”.'))),
      group(tt('Yeni kısayol'), h('div', { class: 'ekl', onkeydown: enter }, h('input', { class: 'in kisa', 'data-k': 'yeni:ad', maxlength: 24, placeholder: tt('ad: sabah'), 'aria-label': tt('Yeni kısayolun adı'), spellcheck: 'false', autocomplete: 'off' }), keySel('yeni:tus', '', () => {}), h('input', { class: 'in uzun', 'data-k': 'yeni:komut', placeholder: tt('komutlar: TOP; GUN; MON; PORT'), 'aria-label': tt('Yeni kısayolun komutları'), spellcheck: 'false', autocomplete: 'off' }), btn('yeni:ekle', tt('Ekle'), add)), fault(tt('yeni')), fault('keys'),
        h('p', null, tt('Listede yalnız tarayıcının ve terminalin kullanmadığı tuşlar var. Bir yere yazı yazarken tuş kısayolları çalışmaz.'))), group(tt('Hazır tuşlar'), h('p', null, tt('Terminalin kendi kısayolları değiştirilemez.') + ' ', link('HELP kısayollar', tt('Listesi'))))];
    },
    duzen() {
      const xs = S().layouts || [], put = (layouts, x) => set({ layouts, ...x }, 'layouts'), tabs = A.ws.tabs;
      const rename = (x, i) => ask({ head: tt('Düzenin adı'), label: tt('Ad'), value: x.n, ok: tt('Kaydet'), run: n => save(A, { layouts: xs.map((q, j) => j === i ? { ...q, n } : q), ...(S().start_layout === x.n ? { start_layout: n } : {}) }) }).then(n => { if (n) A.duzen.renamed(x.n, n); draw(); });
      return [group(tt('Açık sekmeyi sakla'), h('div', { class: 'ekl' }, h('select', { class: 'in', 'data-k': 'sekme', 'aria-label': tt('Saklanacak sekme') }, tabs.map((t, i) => h('option', { value: i, selected: i === A.ws.cur }, `${t.n} (${codes(A.ws.tree(i)).join(' · ')})`))), btn('sakla', tt('Düzen olarak sakla…'), () => A.duzen.keep(+root.querySelector('[data-k=sekme]').value).then(() => draw()))), h('p', null, tt('Paneller, sembolleri, seçimleri ve bağ renkleri birlikte saklanır. Aynı iş alt çubuktaki “Düzen” düğmesindedir.'))),
        group(tt('Kayıtlı düzenler'), list('duzen', xs.map(x => ({ c: x.n, n: x.n, d: codes(x.t).join(' · ') })), o => put(o.map(i => xs[i])), (r, i) => [sketch(xs[i].t), h('b', null, r.n), h('span', { class: 'ac1' }, r.d)],
          (r, i) => [btn(`duzen:${r.c}:ac`, tt('Aç'), () => A.duzen.open(xs[i])), A.duzen.changed(r.n) ? btn(`duzen:${r.c}:guncelle`, tt('Güncelle'), () => A.duzen.update(r.n).then(() => draw())) : null, btn(`duzen:${r.c}:ad`, tt('Adı…'), () => rename(xs[i], i))]) || h('p', null, tt('Kayıtlı düzen yok.')), fault('layouts'),
          h('p', null, tt('Aç: düzen kendi adındaki sekmede açılır. Güncelle: o sekmede panelleri değiştirdiysen yeni hali saklanır. Komut satırına “düzen” ve adını yazmak da açar: düzen sabah turu.')))];
    },
    tasi() {
      const file = h('input', { type: 'file', accept: '.json,application/json', hidden: true, onchange: async e => { const f = e.target.files[0]; e.target.value = ''; if (!f) return; let v; try { v = JSON.parse(await f.text()); } catch { return toast(tt('Bu dosya okunamadı; terminal-ayarlari-….json dosyasını seç.'), 'bad'); } all('ayar_al', { file: v }); } });
      const out = async () => { const r = await act('ayar_aktar').catch(e => toast(e.message, 'bad')); if (!r?.file) return; const a = h('a', { href: URL.createObjectURL(new Blob([JSON.stringify(r.file, null, 1)], { type: 'application/json' })), download: r.name }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); };
      const reset = () => ask({ head: tt('Bütün kişisel ayarlar varsayılana dönsün mü?'), note: tt('Görünüm, açılış, üst şerit, borsalar, kapattığın veri kaynakları, varsayılanlar, favoriler, kısayollar, kendi düzenlerin ve sütun seçimlerin silinir. Portföy, notlar, alarmlar, izleme listeleri, anahtarlar ve açık sekmeler durur. Bu ekrandan çıkmadan geri alabilirsin.'), ok: tt('Hepsini sıfırla') }).then(v => v && all('ayar_sifirla', {}));
      return [group(tt('Ayar dosyası'), h('div', { class: 'ekl' }, btn('aktar', tt('Dosyaya aktar'), out), btn('al', tt('Dosyadan al…'), () => file.click()), btn('sifirla', tt('Hepsini sıfırla…'), reset, { c: 'no' }), file),
          h('p', null, tt('Dosyaya girenler: bu ekrandaki görünüm, açılış, üst şerit, borsa, veri kaynağı ve varsayılan seçimleri, favoriler, kısayollar, kayıtlı düzenler, sütun seçimleri ve dondurulmuş listeler. Girmeyenler: portföy, işlemler, notlar, alarmlar, izleme listeleri, kayıtlı taramalar ve stratejiler, anahtarlar, ağ ayarları. Onları da taşımak için aşağıdaki “Başka bilgisayara taşı” bölümünü kullan.'))),
        (D.forms || []).map((b, i) => render(b, bk, i)),
        group(tt('Ağdan erişim'), check('lan', tt('Aynı ağdaki cihazlardan erişime izin ver')), write('port', tt('Kapı numarası'), { num: 1, w: 80 }), h('p', null, tt('Bu iki ayar programı yeniden başlatınca geçerli olur. Erişim kapalıyken terminal yalnız bu bilgisayardan açılır. Açıkken aynı ağdaki cihaz bir kez bağlantı anahtarını girer; anahtarı bilmeyen hiçbir şey göremez ve değiştiremez. Ev ağında şifresiz HTTP kullanılır; güvenmediğin ağda açma.'))),
        D.lan ? render(D.lan, bk, 9) : null,
        group(tt('Yapay zekâ'), h('div', { class: 'ays ck' }, h('div', null, h('label', null, h('input', { type: 'checkbox', 'data-k': 'ai_portfoy', checked: !!S().ai_portfoy, onchange: e => paylas(A, e.target.checked).then(v => { draw(); if (v) flash(tt('Kaydedildi')); }, x => { toast(tell(x), 'bad'); draw(); }) }), tt('Portföyümü yapay zekâya aç')), h('small', null, paylasNotu()))),
          h('p', null, tt('Yapay zekâ programını terminale bağlamak için gereken satır, Excel ve Python adresleriyle birlikte Bağla ekranında.') + ' ', link('API', tt('Bağla ekranını aç')))),
        group(tt('İsteğe bağlı anahtar'), write('evds_key', tt('TCMB EVDS anahtarı'), { pass: 1, w: 240 }), h('p', null, tt('Terminal anahtarsız çalışır; anahtar yalnız TCMB veri merkezinin bütün serilerini açar. Bu bilgisayardaki kişisel veritabanında durur.')))];
    },
  };

  function draw() {
    clearTimeout(late); late = 0; if (gone) return; if (pressed()) { late = -1; calm().then(() => { if (late === -1) draw(); }); return; }
    const a = document.activeElement, has = root.contains(a), k = has ? a.dataset.k : null, typed = has && a.matches(TEXT) ? [a.value, a.selectionStart, a.value !== a.defaultValue] : null, at = q => root.querySelector(`[data-k="${CSS.escape(q)}"]`);
    const keep = new Map([...root.querySelectorAll('input[data-k*="yeni"],select[data-k="yeni:tus"]')].map(e => [e.dataset.k, e.value]));          // eklenmek üzere yazılanlar
    const on = D.b !== 'tasi';
    clear(root).append(h('div', { class: 'ay' }, h('div', { class: 'ayt' }, h('span', null, on ? tt('Her değişiklik hemen uygulanır ve saklanır. ') : tt('Ayarların dosyası, yedekler ve bu bilgisayara özgü ayarlar. '), done),
      btn('geri', tt('Son değişikliği geri al'), () => { const old = undo; all('ayar_geri', { old }).then(() => { undo = null; draw(); }); }, { off: !undo }), on ? btn('varsayilan', tt('Bu bölümü varsayılana döndür'), () => all('ayar_sifirla', { b: D.b }), { off: !changed() }) : null), V[D.b]()));
    for (const e of root.querySelectorAll(TEXT)) e.defaultValue = e.value;          // sonraki çizimde, yazılıp daha gönderilmemiş metin bununla ayırt edilir
    for (const [q, v] of keep) if (v && at(q)) at(q).value = v;
    if (wrong && at(wrong[0])) { at(wrong[0]).value = wrong[1]; at(wrong[0]).setAttribute('aria-invalid', 'true'); }
    if (!k) return;
    let e = at(k);
    if (!e || e.disabled) e = e?.closest('li')?.querySelector('.ib:enabled') || root.querySelector(`[data-k^="${CSS.escape(k.split(':')[0])}:"]:enabled`) || root.querySelector('[data-k=varsayilan]:enabled');
    e?.focus({ preventScroll: true }); if (typed && e?.dataset.k === k) { if (typed[2]) e.value = typed[0]; try { e.setSelectionRange(typed[1], typed[1]); } catch { /* parola ve sayı kutusu */ } }
  }
  // Bölümde varsayılandan farklı bir şey var mı: sunucunun yanıtı beklenmeden de doğru olsun
  const changed = () => D.changed?.includes('gp.ind') || Object.entries(D.def || {}).some(([k, v]) => k === 'layouts' ? D.changed.includes(k) : JSON.stringify(S()[k]) !== JSON.stringify(v));
  draw();
  return {
    update(d) { const moved = d.b !== D.b; D = d; if (moved) { err = undo = wrong = null; done.textContent = ''; } draw(); if (moved) bk.panel.body.scrollTop = 0; },
    destroy() { clearTimeout(timer); clearTimeout(late); gone = true; },
  };
}
