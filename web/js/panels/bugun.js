// Ana ekranın tepesi: endeksin günü, günün üç cümlesi, kendi oynaklığına göre en sert hareketler ve keşif kartları.
// data: {bas: {ad, gun, hal, seans, px, dec, pct, cmd, s, scmd}, cum: [{s, cmd, tip, notr}], not, sert: {title, sub, rows: [{code, name, sym, pct, z, ne, cmd}], why, cmd, tip, note, empty}, kart: {title, rows: [{title, v, c, s, cmd}]}}
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { href, link } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

// Cümlenin içindeki oranlar ve işaretli sayılar öne çıkar: işaretli olan yönünün renginde, ötekiler yalnız kalın. notr: işaret fiyatın yönü değilse (faiz) renk yok. Ad içindeki sayıya (Nikkei 225) dokunulmaz.
const SAYI = /([−+]\u2060?%?\d(?:[\d.,]*\d)?%?|%\d(?:[\d.,]*\d)?|\d(?:[\d.,]*\d)?%)/;          // \u2060: F.bitis eksiyi sayısına bağlar
export const vurgu = (t, notr) => F.bitis(t).split(SAYI).map((x, i) => i % 2 ? h('b', { class: notr ? null : x[0] === '+' ? 'up' : x[0] === '−' ? 'down' : null }, x) : x);
const ZMAX = 6;          // çubuğun tamamı: sıradan bir günün bu kadar katı

export function mount(el, data, bk) {
  const root = h('div', { class: 'bgn' });
  el.append(root);
  // Bütün satırı bir komuta götüren bağlantı: gerçek adres taşır, orta tık yeni sekmede açar
  const go = (cmd, cls, ...x) => h(cmd ? 'a' : 'div', { class: cls, ...(cmd ? { href: href(cmd), onclick: e => { e.preventDefault(); bk.open(cmd, { split: e.metaKey || e.ctrlKey }); } } : {}) }, ...x);

  function bas(q) {
    return [h('h2', null, q.hal === 'son' ? tt('Son seans') : tt('Bugün'), h('small', null, q.gun), h('span', { class: 'sp0' }), h('small', { class: q.hal === 'acik' ? 'good' : null }, q.seans)),
      go(q.cmd, 'bgi', h('span', null, q.ad), q.px != null ? h('b', null, F.px(q.px, q.dec)) : null, q.pct != null ? h('b', { class: F.tone(q.pct, 'pct') }, F.pct(q.pct, 2, true)) : null),
      q.s ? go(q.scmd, 'bgs', vurgu(q.s)) : null];
  }
  const cumle = x => h('li', { 'data-tip': x.tip }, go(x.cmd, 'bgc', h('span', null, vurgu(x.s, x.notr)), h('i', { 'aria-hidden': 'true' }, '→')));

  function sert(q) {
    const hd = h('h3', { 'data-tip': q.tip }, q.title, h('small', null, q.sub), h('span', { class: 'sp0' }), link(bk, q.cmd, tt('hepsi')));
    if (!q.rows.length) return h('section', { class: 'bgh' }, hd, h('p', { class: 'mute' }, q.empty));
    return h('section', { class: 'bgh' }, hd, h('table', null, h('tbody', null, q.rows.map(r => h('tr', { class: 'rc', onclick: e => { if (!e.defaultPrevented) bk.open(r.cmd || r.sym + ' DES', { split: e.metaKey || e.ctrlKey }); } },
      h('td', { class: 'l', 'data-tip': r.name }, link(bk, r.sym + ' DES', r.code)),
      h('td', { class: F.tone(r.pct, 'pct') }, F.pct(r.pct, 1, true)),
      h('td', { class: 'l bgz' }, h('i', null, h('u', { class: r.pct < 0 ? 'eksi' : null, style: { width: Math.min(1, Math.abs(r.z) / ZMAX) * 100 + '%' } })), h('span', null, tt`${F.num(Math.abs(r.z), 1)} kat`)),
      h('td', { class: 'l bgn1' + (q.why && !r.ne ? ' mute' : '') }, q.why ? r.ne || tt('belirgin neden yok') : r.name))))),
      q.note ? h('p', { class: 'mute' }, q.note) : null);
  }
  const kart = q => h('section', { class: 'bgk' }, h('h3', null, q.title), h('div', null, q.rows.map(x => go(x.cmd, 'bgq', h('span', null, x.title), h('b', { class: x.c || null }, x.v), h('small', null, vurgu(x.s))))));

  function draw(D) {
    clear(root).append(...[
      h('div', { class: 'bga' + (D.sert && (D.bas || D.cum) ? ' iki' : '') },
        D.bas ? h('section', { class: 'bgb' }, bas(D.bas), D.cum?.length ? h('ol', null, D.cum.map(cumle)) : null, D.not ? h('p', { class: 'mute' }, D.not) : null) : null,
        D.sert ? sert(D.sert) : null),
      D.kart?.rows?.length ? kart(D.kart) : null].filter(Boolean));
  }
  draw(data);
  return { update: draw };
}
