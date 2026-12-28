// API ekranı ("Bağla"): terminalin verisini yapay zekâ programına, hesap tablosuna ve Python'a açan satırlar. Yollar sunucudan gelir; burada seçilir, kopyalanır, sınanır.
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act, get, tell } from '../core/net.js';
import { ask } from '../ui/soru.js';
import { save } from '../ui/tercih.js';
import { toast } from '../ui/toast.js';
import { kod, tt } from '../core/dil.js';

const KOK = `http://127.0.0.1:${location.port || 80}`, TR = kod === 'tr';
const AD = TR ? { tablo: 'tablo', ondalik: 'ondalik', dil: 'dil', alan: 'alan' } : { tablo: 'table', ondalik: 'decimal', dil: 'lang', alan: 'field' };          // adresler okunaklı olsun: sunucu iki dildeki adı da tanır
const enc = s => encodeURIComponent(s).replace(/%20/g, '+').replace(/%3A/g, ':').replace(/%2C/g, ',');
export const copy = t => navigator.clipboard.writeText(t).then(() => toast(tt('Panoya kopyalandı'), 'good'), () => toast(tt('Tarayıcı panoya yazmaya izin vermedi'), 'bad'));

// Kişisel kayıtları yapay zekâya açan anahtar; AYAR ekranında da aynısı durur. Açmak onay ister, kapatmak istemez. Dönen değer: değişti mi
export const paylasNotu = () => tt('Açarsan portföyün, işlemlerin, notların, alarmların ve izleme listelerin de okunabilir. Yapay zekâ okuduğu her şeyi modelinin çalıştığı yere, çoğunlukla onu yapan şirkete gönderir. Kapalıyken terminal bu kayıtları vermez ve varlıklarını bile söylemez.');
export async function paylas(app, on) {
  if (!on) { await save(app, { ai_portfoy: false }); return true; }
  return !!await ask({ head: tt('Kişisel kayıtların yapay zekâya açılsın mı?'), note: tt('Portföyün, işlemlerin, notların, alarmların ve izleme listelerin bağladığın programa açılır; o da okuduğunu modelinin çalıştığı yere gönderir. İstediğin an kapatabilirsin, ama gönderilmiş olan geri alınamaz.'), ok: tt('Paylaş'), run: () => save(app, { ai_portfoy: true }) });
}

export function mount(root, data, bk) {
  const A = bk.app, st = (bk.states ||= {}).baglan ||= {}; let D = data, son = data.son, gone = false, timer = 0, ac = null, dene = null;
  st.kim ??= 'kod'; st.ond ??= D.ondalik; st.t ??= D.komut;
  root.style.removeProperty('display'); root.classList.add('bag');
  const M = D.mcp, satir = (t, ad) => h('div', { class: 'kop' }, h('code', null, t), h('button', { class: 'bt', type: 'button', 'aria-label': tt`Kopyala: ${ad}`, onclick: () => copy(t) }, tt('Kopyala')));
  const adim = (...xs) => h('ol', null, xs.filter(Boolean).map(x => h('li', null, x))), link = (cmd, t) => h('button', { class: 'lnk', type: 'button', onclick: e => bk.open(cmd, { split: e.metaKey || e.ctrlKey }) }, t);
  const segs = (ad, ops, v, f) => h('div', { class: 'seg', role: 'group', 'aria-label': ad }, ops.map(([k, l]) => h('button', { type: 'button', 'aria-pressed': String(k === v), onclick: () => f(k) }, l)));
  const izin = () => M.izin ? tt('Mac, ilk bağlantıda programın bu klasördeki dosyalara erişmesi için izin isteyebilir; izin vermezsen bağlantı kurulmaz.') : null;

  // -- 1: yapay zekâ --
  const KIM = [['kod', 'Claude Code'], ['masaustu', 'Claude Desktop'], ['cursor', 'Cursor'], ['baska', tt('Başka program')]];
  const dosyaya = (yer, bitir) => adim([yer, satir(M.json, 'JSON')], [tt('Dosyada başka sunucular varsa satırın hepsini değil, yalnız bu bölümü mcpServers parantezinin içine ekle:'), satir(M.parca, tt('yalnız bu bölüm'))], bitir, izin());
  const YOL = {
    kod: () => adim([tt('Bilgisayarının komut satırını aç (Mac: Terminal, Windows: PowerShell), bu satırı yapıştır ve Enter\'a bas:'), satir(M.kod, 'Claude Code')], tt`Claude Code'u yeniden başlat ve /mcp yaz: listede ${D.ad} bağlı görünmeli.`, izin()),
    masaustu: () => dosyaya([tt('Claude Desktop\'ta Settings → Developer → Edit Config yolunu izle. Açılan dosya boşsa bu satırı yapıştır:'), ' ', h('small', null, M.masaustu)], tt('Dosyayı kaydet, Claude\'u bütünüyle kapatıp yeniden aç.')),
    cursor: () => dosyaya([tt('Şu dosyayı aç, yoksa oluştur ve bu satırı yapıştır:'), ' ', h('small', null, M.cursor)], tt('Dosyayı kaydet, Cursor\'ı yeniden başlat.')),
    baska: () => adim([tt('MCP destekleyen her program olur. Yerel sunucu eklerken komut olarak bunu ver:'), satir(M.komut, tt('komut'))], [tt('Ayarı dosyadan okuyorsa:'), satir(M.json, 'JSON')], tt('LM Studio (0.3.17 ve sonrası) modeli kendi bilgisayarında çalıştırır: okunan veri dışarı gitmez. Program sekmesinde Install → Edit mcp.json yolunu izle, aynı satırı yapıştır.'), izin()),
  };
  const durum = h('p', { class: 'dur', role: 'status' });
  function yazDurum() {
    clear(durum).append(h('i', { class: 'dot' + (son?.n ? ' on' : '') }), son?.n ? (son.ne ? tt`Bağlandı. Son istek ${F.ago(son.at)}: ${son.kim}, ${son.ne}` : tt`Bağlandı. Son istek ${F.ago(son.at)}: ${son.kim}`) : tt('Terminal açıldığından beri bir yapay zekâ programından istek gelmedi.'));
  }
  async function sina(e) {
    const b = e.currentTarget; b.disabled = true; dene = { t: tt('Sınanıyor…') }; yazDene();
    try { const r = await act('mcp_dene'); dene = r.px ? { c: 'good', t: tt`Çalışıyor: ${r.sn} saniyede ${r.n} araç ve bir fiyat geldi (AAPL ${F.f(r.px, 'px')}, ${F.f(r.d, 'date')}).` } : { c: 'warn', t: tt`Komut çalışıyor ama veri gelmedi: ${r.ne}` }; } catch (x) { dene = { c: 'bad', t: tell(x) }; }
    b.disabled = false; yazDene();
  }
  const denek = h('span', { class: 'snc', role: 'status' }), yazDene = () => { denek.className = 'snc ' + (dene?.c || ''); denek.textContent = dene?.t || ''; };
  const yapay = () => [h('h3', null, tt('1. Yapay zekâ programın')),
    h('p', null, tt('Claude ya da Cursor gibi bir program, sorduğun soruyu yanıtlarken bu terminalin fiyatlarına, mali tablolarına ve ekranlarına bakabilir. Yalnız okur: alım satım yapamaz, hiçbir şeyi değiştiremez.')),
    segs(tt('Kullandığın program'), KIM, st.kim, k => { st.kim = k; draw(); }), YOL[st.kim](),
    h('div', { class: 'sna' }, h('button', { class: 'bt', type: 'button', onclick: sina }, tt('Bağlantı komutunu sına')), denek), durum,
    h('h4', null, tt('Ne sorabilirsin')), h('ul', { class: 'sor1' }, D.sorular.map(q => h('li', null, h('span', null, q), h('button', { class: 'lnk', type: 'button', 'aria-label': tt`Kopyala: ${q}`, onclick: () => copy(q) }, tt('Kopyala'))))),
    h('p', null, tt`Program başka bir yerden yanıt veriyorsa sorunun sonuna “${D.ad}'den bak” diye ekle.`),
    h('details', null, h('summary', null, tt`Kullandığı ${D.araclar.length} araç`), h('dl', null, D.araclar.map(x => [h('dt', null, x.n, h('small', null, x.k)), h('dd', null, x.d)]))),
    h('h4', null, tt('Kişisel kayıtların')),
    h('div', { class: 'pay' }, h('label', null, h('input', { type: 'checkbox', checked: !!A.settings.ai_portfoy, onchange: async e => { const on = e.target.checked; try { await paylas(A, on); } catch (x) { toast(tell(x), 'bad'); } draw(); } }), tt('Portföyümü yapay zekâya aç')),
      h('b', { class: A.settings.ai_portfoy ? 'warn' : 'good' }, A.settings.ai_portfoy ? tt('Paylaşılıyor') : tt('Paylaşılmıyor'))),
    h('p', null, paylasNotu()), h('p', null, tt('Bu anahtar terminalin verdiği araçları kapsar. Bilgisayarında komut çalıştırmasına izin verdiğin bir yardımcı, dosyaları kendisi de okuyabilir.'))];

  // -- 2: hesap tablosu --
  const adres = n => `${KOK}/api/csv?t=${enc(st.t)}${n > 1 ? `&${AD.tablo}=${n}` : ''}&${AD.dil}=${kod}${st.ond === ',' ? `&${AD.ondalik}=,` : ''}`;
  const liste = h('div', { class: 'tbs', 'aria-live': 'polite' });
  async function getir() {
    ac?.abort(); ac = new AbortController(); const benim = ac;
    if (!liste.firstChild) liste.append(h('p', { class: 'mute' }, tt('Yükleniyor…')));
    try {
      const v = await get('csv', { t: st.t, tablo: 'liste', bicim: 'json', dil: kod }, ac.signal); if (gone || ac !== benim) return;
      const ana = v.tables.find(x => x.main) || v.tables[0];
      clear(liste).append(...v.tables.map(x => { const u = x === ana ? adres(0) : adres(x.n); return h('div', { class: 'tb1' + (x === ana ? ' ana' : '') }, h('b', null, x.title), h('small', null, x === ana ? tt`Ana tablo: ${x.rows} satır, ${x.columns} sütun` : tt`${x.rows} satır, ${x.columns} sütun`), satir(u, x.title), h('a', { class: 'lnk', href: u.replace(KOK, ''), download: '' }, tt('İndir'))); }));
    } catch (e) { if (!gone && ac === benim && e.name !== 'AbortError') clear(liste).append(h('p', { class: 'bad' }, tell(e))); }
  }
  const tek = () => `${KOK}/api/csv?s=${enc(D.ornek)}&${AD.alan}=px`;
  const formul = () => tt`=SAYIDEĞERİ(WEBHİZMETİ("${tek()}");".";",")`;          // işlevlerin adı ve ayırıcı Excel'in dilindedir; sözlükten gelir
  function tabloKapisi() {
    const i = h('input', { class: 'in', value: st.t, 'aria-label': tt('Komut'), spellcheck: 'false', autocomplete: 'off', placeholder: 'AAPL HP 5Y' });
    const git = e => { e.preventDefault(); const v = i.value.trim(); if (!v) return i.focus(); st.t = v; clear(liste); getir(); };
    getir();
    return [h('h3', null, tt('2. Excel ve LibreOffice')), h('p', null, tt('Her ekranın her tablosunun bir adresi var. Adresi bir kez bağla; dosyanda “Yenile” dediğinde yeni sayılar gelir. Terminal açık olmalı.')),
      h('form', { class: 'ekl', onsubmit: git }, h('label', null, tt('Hangi ekran?')), i, h('button', { class: 'bt', type: 'submit' }, tt('Tablolarını göster')), h('label', null, tt('Ondalık')), segs(tt('Ondalık işareti'), [['.', '345.67'], [',', '345,67']], st.ond, v => { st.ond = v; draw(); })),
      liste,
      h('dl', { class: 'yap' }, h('dt', null, tt('Excel, Windows')), h('dd', null, tt('Veri sekmesi → Web\'den → adresi yapıştır → Tamam → Yükle.')), h('dt', null, 'LibreOffice'), h('dd', null, tt('Sheet → External Links → adresi yapıştır, Enter\'a bas, tabloyu seç. “Update every” kutusu düzenli yeniler.')),
        h('dt', null, tt('Excel, Mac')), h('dd', null, tt('Mac\'teki Power Query\'de web kaynağı yok. “İndir” ile dosyayı al, Excel\'le aç.')), h('dt', null, 'Google Sheets'), h('dd', null, tt('Bu bilgisayara ulaşamaz, çünkü adresleri kendi sunucusundan okur. Dosyayı indirip içe aktar.'))),
      h('h4', null, tt('Bir hücreye tek sayı')), satir(formul(), tt('formül')), h('p', null, tt('Windows\'taki Excel\'de ve LibreOffice\'te çalışır; px son fiyattır.'), kod === 'en' ? null : ' ' + tt('Excel\'in İngilizceyse işlevlerin adı NUMBERVALUE ve WEBSERVICE\'tir.')), h('p', null, link('FLDS', tt('Öteki alanların adları')))];
  }

  // -- 3: Python --
  const YONTEM = () => [[`t.history("${D.ornek}", "5Y")`, tt('Fiyat geçmişi; liste verirsen kapanışlar yan yana')], [`t.table("${D.ornek} RV")`, tt('Bir ekranın ana tablosu')], ['t.screen("US", "pe<12 & roe>15")', tt('Koşula uyan hisseler')], [`t.financials("${D.ornek}", "income")`, tt('Mali tablo')], ['t.series("FRED.UNRATE")', tt('Ekonomi serisi')]];
  const python = () => [h('h3', null, tt('3. Python ve Jupyter')), h('p', null, tt('pandas kuruluysa tek satır yeter:')), satir(`import pandas as pd; df = pd.read_csv("${KOK}/api/csv?t=${enc(st.t)}&${AD.dil}=${kod}")`, 'pandas'),
    h('p', null, tt('Daha rahatı, programla gelen tek dosyalık istemci. Kurulum istemez; terminal.py dosyasını kendi klasörüne de kopyalayabilirsin.')), satir(`import sys; sys.path.append(${JSON.stringify(D.istemci)}); from terminal import Terminal; t = Terminal()`, tt('istemci')),
    h('dl', { class: 'yap yon' }, YONTEM().map(([k, v]) => [h('dt', null, h('code', null, k)), h('dd', null, v)])), TR ? h('p', null, tt('Yöntemlerin Türkçe adları da var: gecmis, tablo, tara, mali, seri.')) : null];

  function draw() {
    const a = root.querySelector('details'), ac1 = a?.open; clear(root).append(h('section', { class: 'bk' }, yapay()), h('div', null, h('section', { class: 'bk' }, tabloKapisi()), h('section', { class: 'bk' }, python())));
    if (ac1) root.querySelector('details').open = true; yazDurum(); yazDene();
  }
  draw();
  // Bağlantı kurulunca ekran bunu kendiliğinden göstersin: kullanıcı ayarı yapıp buraya dönecek
  const bak = async () => { if (!document.hidden && root.isConnected) try { son = await get('arac_son'); if (!gone) yazDurum(); } catch { /* sunucu kapanmış olabilir */ } if (!gone) timer = setTimeout(bak, 5000); };
  timer = setTimeout(bak, 5000);
  return {
    update(d) { if (JSON.stringify({ ...d, son: 0 }) === JSON.stringify({ ...D, son: 0 })) { son = d.son; yazDurum(); return; } if (d.komut !== D.komut) st.t = d.komut; D = d; son = d.son; clear(liste); draw(); },
    destroy() { gone = true; clearTimeout(timer); ac?.abort(); },
  };
}
