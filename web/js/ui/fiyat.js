// "Hisse fiyatlarını aç" penceresi: kaynak seçimi yapılmış ama fiyat siteleri kapalıysa bir kez çıkar; ilk açılışta tur bitince, sonra program açılırken.
// Karar kullanıcınındır: koşulların adresleri pencerededir, "Şimdi değil" hiçbir şeyi değiştirmez. Aynı anahtar AYAR veri kaynakları ekranında durur.
import { h } from '../core/dom.js';
import { act, get, tell } from '../core/net.js';
import { toast } from './toast.js';
import { tt } from '../core/dil.js';
import { FIYAT } from './kaynaksec.js';

const YER = 'bt.fiyat', ASIL = ['cnbc', 'yahoo'];                        // ikisi de kapalıyken hisse ekranları boştur (bt/fn/_kaynaksec.py FIYAT)
const goruldu = () => { try { return !!localStorage.getItem(YER); } catch { return false; } };

// ks: [{k, n, url}] fiyat siteleri
export async function fiyatSor(app, ks) {
  if (globalThis.BT_DEMO || goruldu() || !ks?.length || document.querySelector('.sor,.tur')) return;
  let s; try { s = await get('ayar'); } catch { return; }
  const kapali = (s.kapali || '').split(' ').filter(Boolean);
  if (s.kaynak_onay === 'bekliyor' || !ASIL.every(k => kapali.includes(k)) || document.querySelector('.sor,.tur')) return;
  try { localStorage.setItem(YER, '1'); } catch { /* yer yok: bir dahaki açılışta yine çıkar */ }
  const at = document.activeElement, err = h('div', { class: 'fe', role: 'alert', hidden: true }), kod = app.fns.get('AYAR')?.kod || 'AYAR';
  const go = h('button', { class: 'bt go', type: 'button', onclick: async () => {
    go.disabled = true; err.hidden = true;
    try { await act('settings', { kapali: kapali.filter(k => !FIYAT.includes(k)).join(' ') }); d.close(); toast(tt('Fiyatlar açıldı. İlk indirme birkaç dakika sürer; ekranlar kendiliğinden dolar.'), 'good', { ms: 9000 }); } catch (e) { err.textContent = tell(e); err.hidden = false; go.disabled = false; }
  } }, tt('Fiyatları aç'));
  const d = h('dialog', { class: 'sor fya', 'aria-label': tt('Hisse fiyatları kapalı'), onclose: () => { d.remove(); at?.isConnected && at.focus?.(); } },
    h('b', null, tt('Hisse fiyatları kapalı')),
    h('p', null, tt('Program yalnız resmî ve açık kaynaklarla başladı: SEC belgeleri, merkez bankaları, istatistik kurumları, kripto, haber başlıkları.')),
    h('p', null, tt('ABD ve dünya hisse fiyatları kapalı, çünkü geldikleri sitelerin koşulları programla okumayı kısıtlıyor. Açana kadar hisse ekranlarının çoğu boş kalır.')),
    h('p', null, tt('Açarsan bilgisayarın bu sitelere doğrudan bağlanır. Önce koşullarını oku; uymak senin sorumluluğundadır.')),
    h('p', { class: 'mute' }, tt('Koşullar:') + ' ', ks.map((q, j) => [j ? ' · ' : '', q.url ? h('a', { href: q.url, target: '_blank', rel: 'noopener noreferrer' }, q.n) : q.n])),
    h('p', { class: 'mute' }, tt('Sonradan açmak ya da kapatmak için yaz:') + ' ', h('code', null, `${kod} ${tt('veri kaynakları')}`)), err,
    h('div', { class: 'sob' }, h('button', { class: 'bt', type: 'button', onclick: () => d.close() }, tt('Şimdi değil')), go));
  document.body.append(d); d.showModal(); go.focus();
}
