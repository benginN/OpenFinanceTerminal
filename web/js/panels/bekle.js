// DCF'nin tepesi: fiyat ne bekliyor? Cümle, istenenin şirketin geçmişiyle kıyası, bir de kullanıcının kendi tahminini denediği kaydırak.
// data: {s: cümle, hukum, ton, tip, olcu: çubukların ölçüsü, cubuk: [{ad, v, hot}], sik: ne kadar sık görülür, soru, lo: ilk değer, v: [yarım puan arayla bir hissenin değeri; eksiyse boş], bas: başlangıç, px, dec, bir, not}
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { tt } from '../core/dil.js';

export function mount(el, data, bk) {
  el.classList.add('hk', 'bkl');
  const st = bk.state || {};
  let D = data;
  function cubuklar() {
    const m = Math.max(...D.cubuk.map(q => Math.abs(q.v)), 1), eksi = D.cubuk.some(q => q.v < 0);
    return h('div', { class: 'bkc' }, h('h4', null, D.olcu), h('dl', null, D.cubuk.map(q => h('div', { class: q.hot ? 'hot0' : null }, h('dt', null, q.ad), h('dd', null, F.pct(q.v, 1)),
      h('i', { 'aria-hidden': 'true', class: eksi ? 'iki' : null }, h('u', { class: q.v < 0 ? 'ek' : null, style: { width: Math.max(.6, Math.abs(q.v) / m * (eksi ? 50 : 100)) + '%' } }))))), D.sik ? h('p', { class: 'bn' }, D.sik) : null);
  }
  function kaydirak() {
    const n = D.v.length - 1, hi = D.lo + n / 2, say = h('b', { class: 'bkx' }), deg = h('b', { class: 'bkv' }), fark = h('span', null), cu = h('p', { class: 'bks', 'aria-live': 'polite' }, say, h('span', { class: 'hkm' }, tt('o zaman bir hissenin değeri')), deg, fark);
    const x = h('input', { type: 'range', min: D.lo, max: hi, step: .5, value: Math.min(hi, Math.max(D.lo, st.x ?? D.bas)), 'aria-label': D.soru, oninput: () => { st.x = +x.value; yaz(); } });
    const yaz = () => {
      const g = +x.value, v = D.v[Math.round((g - D.lo) * 2)], r = v == null ? null : (v / D.px - 1) * 100;
      say.textContent = F.pct(g, 1, true); deg.textContent = v == null ? '–' : F.px(v, D.dec) + ' ' + D.bir;
      fark.className = 'hkm'; fark.textContent = v == null ? tt('Bu varsayımlarla hisseye değer kalmıyor.') : Math.abs(r) < .5 ? tt('bugünkü fiyat kadar') : r < 0 ? tt`bugünkü fiyatın ${F.pct(-r, 0)} altında` : tt`bugünkü fiyatın ${F.pct(r, 0)} üstünde`;
      x.setAttribute('aria-valuetext', `${say.textContent}, ${deg.textContent}`);
    };
    yaz();
    const uc = v => h('span', { class: 'hkm' }, F.pct(v, 0, true));
    return h('div', { class: 'bkk' }, h('h4', null, tt('Sence kaç olur?')), h('p', { class: 'hkm' }, D.soru), h('label', null, uc(D.lo), x, uc(hi)), cu, h('p', { class: 'bn' }, D.not));
  }
  function draw() {
    clear(el).append(h('div', { class: 'bkb', 'data-ton': D.ton }, D.hukum ? h('b', { class: 'hkh', 'data-tip': D.tip }, h('i', { 'aria-hidden': 'true' }, '●'), h('span', null, D.hukum)) : '', h('p', null, D.s)),
      h('div', { class: 'bkg' }, D.cubuk.length ? cubuklar() : '', D.v.some(v => v != null) ? kaydirak() : ''));
  }
  draw();
  return { update(d) { D = d; draw(); }, destroy() {} };
}
