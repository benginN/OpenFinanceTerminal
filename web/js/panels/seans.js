// Seans çizelgesi: her borsanın açık olduğu saatler, kullanıcının saatiyle bugün. Satıra tıklayınca o borsanın özeti açılır.
// data: {title, sub, note, t0: gün başı, rows: [{id, n, g: bölge, s: [[açılış, kapanış]…], off: kaç gün sonrasının saatleri (0 bugün), l: yerel saat farkı (sn), nx: sıradaki değişiklik, f: izleniyor}]}
import { h, clear, rove } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { tt } from '../core/dil.js';

const DAY = 86400, HOURS = [0, 3, 6, 9, 12, 15, 18, 21, 24];

export function mount(el, data, bk) {
  let D = data;
  const root = h('div', { class: 'sea', role: 'list', 'aria-label': data.title });
  el.append(h('h3', null, data.title, h('small', null, data.sub)), root, h('p', { class: 'bn' }, data.note));
  const at = t => (t - D.t0) / DAY * 100, span = xs => xs.map(([a, z]) => `${F.time(a)}–${F.time(z)}`).join(', ');
  function row(r, now) {
    const on = !r.off && r.s.some(([a, z]) => a <= now && now < z);
    const tip = (r.off ? tt`${r.n}: bugün seans yok. Sıradaki gün ${F.yer()} saatiyle ${span(r.s)}, orada ${span(r.s.map(([a, z]) => [a + r.l, z + r.l]))}.` : tt`${r.n}: bugün ${F.yer()} saatiyle ${span(r.s)}, orada ${span(r.s.map(([a, z]) => [a + r.l, z + r.l]))}.`) + ' ' + (on ? tt('Şu an açık') : tt`Açılış ${r.nx}`);
    return h('div', { class: 'ser' + (on ? ' on' : r.off ? ' off' : ''), role: 'button', tabindex: -1, 'data-tip': tip, 'aria-label': tip, onclick: () => bk.open(`MKT m=${r.id}`) },
      h('b', null, (r.f ? '★ ' : '') + r.n),
      h('i', null, r.s.map(([a, z]) => { const x = Math.max(0, at(a)), y = Math.min(100, at(z)); return h('u', { style: { left: x + '%', width: Math.max(.3, y - x) + '%' } }); })));
  }
  const keys = rove(root, '.ser');
  function draw() {
    const now = Date.now() / 1000, x = at(now), out = [h('div', { class: 'sex' }, h('b'), h('i', null, HOURS.map(k => h('span', { style: { left: k / 24 * 100 + '%' } }, String(k).padStart(2, '0')))))];
    let g = '';
    for (const r of D.rows) { if (r.g !== g) { g = r.g; out.push(h('div', { class: 'seg0' }, g)); } out.push(row(r, now)); }
    clear(root).append(...out, h('div', { class: 'sen', hidden: x < 0 || x > 100, style: { '--x': x / 100 } }, h('span', null, F.time(now))));
    keys();
  }
  draw();
  const stop = setInterval(draw, 60000);
  return { update(d) { D = d; draw(); }, destroy() { clearInterval(stop); } };
}
