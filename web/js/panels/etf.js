// Fonların ısı haritası: sınıf sınıf eşit kutular, renk dönem getirisi. Ölçek bütün sınıflarda aynıdır, sınıflar arası kıyas bozulmasın.
// data: {title, sub, note, cmd: tıklanınca açılan ekran, lim: rengin doyduğu %, p: dönemin adı, last: son gün, groups: [{n, med, x: [{y: sembol, c: kod, l: etiket, v: gösterilen %, f: fiyat %, t: temettü dahil %, q: temettüsü eksik, n: ad, a: alt sınıf, px, dc, cc, d: fiyatın günü}]}]}
import { h, clear, rove } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { mixer } from '../ui/charts.js';
import { saveCsv } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

export function mount(el, data, bk) {
  let D = data;
  const st = bk.state || {}, root = h('div', { class: 'etf' }), head = h('h3', { class: 'eth' }), note = h('p', { class: 'bn' });
  el.append(head, root, note);
  const keys = rove(root, '.et');
  const dec = () => D.lim <= 5 ? 2 : 1, ok = v => typeof v === 'number';
  function tip(x) {
    const r = [`${x.n} (${x.c})`, ok(x.t) && Math.abs(x.t - x.f) > .004 ? tt`${D.p}: fiyat ${F.pct(x.f, 2, true)}, temettü dahil ${F.pct(x.t, 2, true)}` : tt`${D.p}: fiyat ${F.pct(x.f, 2, true)}` + (x.q ? ', ' + tt('dağıtım listesi daha inmedi') : '')];
    if (ok(x.px)) r.push(`${F.px(x.px, x.dc)} ${x.cc}, ${F.short(x.d)}${x.d !== D.last ? tt(' (bu fonun son işlem günü)') : ''}`);
    return r.join('. ');
  }
  function csv() {
    saveCsv(D.title, [tt('Sınıf'), tt('Alt sınıf'), tt('Kod'), tt('Etiket'), tt('Ad'), tt`Fiyat, ${D.p}`, tt`Temettü dahil, ${D.p}`, tt('Son'), tt('Para')], D.groups.flatMap(g => g.x.map(x => [g.n, x.a, x.c, x.l, x.n, x.f, x.t, x.px, x.cc])), ['str', 'str', 'str', 'str', 'str', 'pct', 'pct', 'px', 'str']);
  }
  function draw() {
    const mix = mixer('dir', -D.lim, D.lim), flip = () => { st.sort = !st.sort; draw(); };
    clear(head).append(D.title, h('small', null, D.sub), h('span', { class: 'sp0' }),
      h('span', { class: 'eto', 'aria-hidden': 'true' }, F.pct(-D.lim, D.lim % 1 ? 1 : 0, true), h('i'), F.pct(D.lim, D.lim % 1 ? 1 : 0, true)),
      h('button', { 'data-tip': st.sort ? tt('Bölge, vade ve sektör sırasına dön') : tt('Her sınıfı en iyiden en kötüye sırala'), onclick: flip }, st.sort ? tt('Sabit sıra') : tt('Getiriye göre sırala')), h('button', { onclick: csv }, 'CSV'));
    const out = [];
    for (const g of D.groups) {
      const xs = st.sort ? [...g.x].sort((a, b) => (ok(b.v) ? b.v : -1e9) - (ok(a.v) ? a.v : -1e9)) : g.x, up = g.x.filter(x => x.v > 0).length, dn = g.x.filter(x => x.v < 0).length;
      const n = g.x.length;
      out.push(h('section', { class: 'etg ' + (n < 4 ? 'e3' : n < 10 ? 'e6' : ''), 'aria-label': g.n },
        h('h4', null, g.n, n < 4 ? null : h('small', null, tt`${up} artıda, ${dn} ekside · medyan ${F.pct(g.med, dec(), true)}`)),
        h('div', { class: 'etb' }, xs.map(x => {
          const m = mix(x.v), t = tip(x);
          return h('div', { class: 'et' + (m ? '' : ' no'), role: 'link', tabindex: -1, 'data-tip': t, 'aria-label': `${x.l}: ${t}`, style: m ? { background: m.bg, color: m.ink } : null, onclick: () => bk.open(`${x.y} ${D.cmd || 'ETFS'}`) },
            h('span', null, x.l), h('b', null, ok(x.v) ? (x.q ? '~' : '') + F.pct(x.v, dec(), true) : F.NONE));
        }))));
    }
    clear(root).append(...out);
    note.textContent = D.note;
    keys();
  }
  draw();
  return { update(d) { D = d; draw(); }, destroy() {} };
}
