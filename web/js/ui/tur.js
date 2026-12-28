// Altı adımlık tur: her adım ekranı gerçekten açar ve anlattığı yeri çerçeveler. İlk açılışta kaynak seçiminden sonra, sonra Yardım'dan başlar.
// adimlar: [{ad, s, cmd}] (bt/fn/_karsila.py); url ve l varsa metnin altına bağlantı gelir. bitti(): tur kapandı. Bitince ya da kapatılınca düzen turdan önceki hâline döner.
import { $, h, clear } from '../core/dom.js';
import { tt } from '../core/dil.js';

const YER = ['#cmd', '.pn.on .sek', '.pn.on .pc', '.pn.on .pb', '.pn.on .ph', '#kis'];

export function tur(app, adimlar, bitti) {
  let i = -1, eski = null, kutu = null, halka = null;
  const ol = () => {
    const e = $(YER[i]), r = e?.offsetParent !== undefined && e.getBoundingClientRect();
    halka.hidden = !r || !r.width; if (halka.hidden) return;
    const b = Math.min(r.height, innerHeight * .6);
    for (const [k, v] of Object.entries({ left: Math.max(2, r.left - 3), top: Math.max(2, r.top - 3), width: Math.min(innerWidth - 6, r.width + 6), height: b + 6 })) halka.style[k] = v + 'px';
  };
  const izle = () => { if (i < 0) return; ol(); setTimeout(izle, 250); };          // ekran arkada yüklenirken hedef yer değiştirir
  function git(n) {
    i = n; const a = adimlar[i], son = i === adimlar.length - 1;
    app.exec(a.cmd, { split: i === 4 && app.ws.count() < 2 });
    clear(kutu).append(h('div', { class: 'trn' }, `${i + 1} / ${adimlar.length}`, h('button', { class: 'trx', type: 'button', onclick: bitir }, tt('Turu kapat'))), h('b', null, a.ad), h('p', null, a.s), ...(a.url ? [h('p', null, h('a', { href: a.url, target: '_blank', rel: 'noopener' }, a.l))] : []),
      h('div', { class: 'trd' }, i ? h('button', { class: 'bt', type: 'button', onclick: () => git(i - 1) }, tt('Geri')) : null, h('button', { class: 'bt go', type: 'button', onclick: () => son ? bitir() : git(i + 1) }, son ? tt('Bitir') : tt('İleri'))));
    kutu.querySelector('.go').focus({ preventScroll: true }); ol();
  }
  function bitir() { if (i < 0) return; i = -1; kutu.remove(); halka.remove(); removeEventListener('keydown', tus, true); app.ws.restore(eski); app.drawTabs(); app.ws.active?.body.focus({ preventScroll: true }); bitti?.(); }
  const tus = e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); bitir(); } };
  function basla() {
    if (i >= 0 || !adimlar?.length) return;
    eski = JSON.parse(JSON.stringify(app.ws.dump()));
    kutu = h('aside', { class: 'tur', role: 'dialog', 'aria-label': tt('Kısa tur') }); halka = h('div', { class: 'trh', 'aria-hidden': 'true' });
    document.body.append(halka, kutu); addEventListener('keydown', tus, true); app.ws.show(app.ws.cur); git(0); izle();
  }
  return { basla, bitir };
}
