// Ekranın tepesindeki yanıtlar: hissede altı soru, öteki türlerde üç. Renk yalnız yanıtın noktasındadır, yanında hep sözcüğü yazar; eşik yanıtın üstüne gelince okunur.
// data: {fiyat: {px, dec, bir, pct, gun, y1, dahil: temettü dahil, ix: {ad, v, cmd}, mcap, usd: dolar karşılığı}, xs: [{id, soru, hukum, ton: good|mid|bad|yok, s: cümle, ek: tamamlayan sayılar, tip: eşik, git: [{cmd, kod, ad}]}], not}
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { link, rich } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

const deg = (v, d = 1) => h('span', { class: F.tone(v, 'pct') }, F.pct(v, d, true));

function fiyat(f, bk) {
  if (!f) return null;
  const x = [h('b', { class: 'hkp' }, F.px(f.px, f.dec), f.bir ? ' ' + f.bir : ''), f.pct == null ? null : h('b', { class: F.tone(f.pct, 'pct') }, F.pct(f.pct, 2, true)), f.gun ? h('span', { class: 'hkm' }, tt`${f.gun} kapanışı`) : null];
  if (f.y1 != null) x.push(h('span', null, h('span', { class: 'hkm' }, (f.dahil ? tt('1 yılda, temettü dahil') : tt('1 yılda')) + ' '), deg(f.y1), f.ix ? [h('span', { class: 'hkm' }, ' · '), link(bk, f.ix.cmd, f.ix.ad), ' ', deg(f.ix.v)] : null));
  if (f.mcap) x.push(h('span', null, h('span', { class: 'hkm' }, tt('Piyasa değeri') + ' '), F.big(f.mcap), f.bir ? ' ' + f.bir : '', f.usd ? h('span', { class: 'hkm' }, ` · ${F.big(f.usd)} $`) : null));
  return h('p', { class: 'hkf' }, x);
}

export function mount(el, data, bk) {
  el.classList.add('hk');
  function draw(D) {
    clear(el).append(...[fiyat(D.fiyat, bk),
      !D.xs.length ? null : h('ul', { class: 'hkl' }, D.xs.map(x => h('li', { 'data-ton': x.ton },
        h('span', { class: 'hkq' }, x.soru),
        h('b', { class: 'hkh', 'data-tip': x.tip }, h('i', { 'aria-hidden': 'true' }, x.ton === 'yok' ? '○' : '●'), h('span', null, x.hukum)),
        h('p', { class: 'hks' }, rich(x.s, bk), x.ek ? [' ', h('span', null, rich(x.ek, bk))] : null),
        h('span', { class: 'hkg' }, x.git.map(g => { const a = link(bk, g.cmd, g.kod); a.dataset.tip = g.ad; a.setAttribute('aria-label', `${g.kod}, ${g.ad}`); return a; }))))),
      D.not ? h('p', { class: 'bn' }, D.not) : null].filter(Boolean));
  }
  draw(data);
  return { update: draw, destroy() {} };
}
