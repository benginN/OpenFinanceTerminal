// Yıllık raporların karşılaştırması: eklenen ya da çıkarılan cümleler başlık başlık (kart), yeniden yazılan cümleler sözcük sözcük (satir). Metin şirketin kendi yazısıdır, çevrilmez.
import { h } from '../core/dom.js';
import { tt } from '../core/dil.js';

export const mount = (root, D, bk) => ({ kart, satir })[D.t](root, D, bk) || {};
const ILK = 6;                                   // ilk bakışta gösterilen başlık ya da cümle

function kalan(root, xs, ciz, st, ad) {              // uzun liste: ilk birkaçı, gerisi düğmeyle
  let n = st.n || ILK; const kutu = h('div', { class: 'fk' }), dug = h('button', { class: 'more', onclick: () => { n = st.n = n + 20; doldur(); } });
  const doldur = () => { while (kutu.childElementCount < Math.min(n, xs.length)) kutu.append(ciz(xs[kutu.childElementCount])); dug.textContent = ad(xs.length - n); dug.hidden = n >= xs.length; };
  doldur(); root.append(kutu, dug);
}

function vurgu(s, span) {                        // aranan sözün geçtiği yerler
  if (!span?.length) return s;
  const out = []; let i = 0; for (const [a, b] of span) { out.push(s.slice(i, a), h('mark', null, s.slice(a, b))); i = b; } out.push(s.slice(i)); return out;
}

const KISA = 80;      // başlık başına ilk bakışta en çok bu kadar sözcük
const soz = s => s.split(' ').length;

function kart(root, D, bk) {
  root.append(h('h3', null, D.title, h('small', null, D.sub)));
  if (!D.kart.length) return void root.append(h('p', { class: 'bn' }, D.bos));
  const st = bk.state || {}, et = D.yon > 0 ? 'ins' : 'del', im = ['', tt('başlığı değişmiş'), D.yon > 0 ? tt('yeni başlık') : tt('kalkan başlık')];
  const para = p => {                            // aynı kalan cümleler üç noktanın arkasında; onlar da görünüyorsa yeni olanlar ayrıca işaretlenir
    const e = h('p'), dugme = () => h('button', { class: 'fk-g', title: tt('Aynı kalan cümleleri göster'), 'aria-label': tt('Aynı kalan cümleleri göster'), onclick: () => ciz(true) }, '…');
    const ciz = tam => {
      const q = p.filter(([d, , v]) => tam || d === 3 || v?.length); let ara = false;
      e.className = q.some(x => x[0] !== 3) ? 'fk-k' : '';
      e.replaceChildren(...p.flatMap(x => { const [d, s, v] = x; if (!q.includes(x)) { if (ara) return []; ara = true; return [dugme(), ' ']; } ara = false; return [h(d === 3 ? et : 'span', { class: d === 3 ? '' : 'fk-a' }, vurgu(s, v)), ' ']; }));
    };
    ciz(false); return e;
  };
  const uzun = ps => {                           // çok uzun ek: ilk paragraflar, gerisi düğmeyle
    let n = 0, i = 0; while (i < ps.length && (i === 0 || n < KISA)) n += ps[i++].reduce((a, [d, s]) => a + (d === 3 ? soz(s) : 0), 0);
    if (i >= ps.length) return ps.map(para);
    const g = ps.slice(i), w = g.flat().reduce((a, [d, s]) => a + (d === 3 ? soz(s) : 0), 0);
    const b = h('button', { class: 'more', onclick: () => b.replaceWith(...g.map(para)) }, tt`Devamını göster (${w} sözcük)`);
    return [...ps.slice(0, i).map(para), b];
  };
  kalan(root, D.kart, k => h('section', { 'data-yon': D.yon }, k.h ? h('h4', null, im[k.hy] ? h('b', { class: 'fk-y' }, im[k.hy]) : null, k.h.trim()) : null, uzun(k.p)), st, n => tt`Kalan ${n} başlığı göster`);
  if (D.not) root.append(h('p', { class: 'bn' }, D.not));
}

function satir(root, D, bk) {
  root.append(h('h3', null, D.title, h('small', null, D.sub)));
  kalan(root, D.s, x => h('p', { class: 'fk-s' }, x.flatMap(([d, s], i) => d ? [/^\s/.test(s) ? ' ' : '', h(d > 0 ? 'ins' : 'del', null, s.trim()), /\s$/.test(s) || d < 0 && x[i + 1]?.[0] > 0 ? ' ' : ''] : [s])), bk.state || {}, n => tt`Kalan ${n} cümleyi göster`);
}
