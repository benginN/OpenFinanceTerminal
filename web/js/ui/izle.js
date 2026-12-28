// Hücrenin izi: mali tablodaki sayıya tıklayınca açılan küçük kart. Sayının tamamı, çıktığı belge, sonradan değiştiyse bütün hâlleri, hesaplandıysa hesabı.
// Hücre: {v, iz: [[yazılan değer, belge, bölünmüşse bugünkü paya göre değer], …], h: 2 iki toplamın farkı (b: çıkarılanın belgesi), dz: değişti} ya da hesaplanan {v, h: 1, iz: [son, ilk], b: [belge, …], dz}.
// Blok: belge [[no, tür, gün, kayıt numarası], …], hesap {kalem: söz}, para {kalem: biçim}, ccy.
import { h } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { hide } from './tip.js';
import { tt } from '../core/dil.js';

let win = null;
const shut = back => { if (!win) return; const w = win; win = null; w.box.remove(); w.at.removeAttribute('aria-expanded'); if (back) w.at.focus({ preventScroll: true }); };
addEventListener('pointerdown', e => { if (win && !win.box.contains(e.target) && e.target !== win.at) shut(); }, true);
document.addEventListener('scroll', e => { if (win && !win.box.contains(e.target)) shut(); }, true);

const belge = b => h('a', { href: `https://www.sec.gov/Archives/edgar/data/${b[3]}/${b[0].replaceAll('-', '')}/${b[0]}-index.htm`, target: '_blank', rel: 'noopener noreferrer', 'data-tip': tt('Belgeyi SEC\'in sitesinde aç') }, `${F.date(b[2])} · ${b[1]}`);
const tam = (v, k) => v == null ? F.NONE : k === 'n2' ? F.num(v, Math.abs(v) < 1 ? 3 : 2) : F.num(v, 0);
const fark = (a, b) => a && b && a * b > 0 ? F.pct((b / a - 1) * 100, Math.abs(b / a - 1) < 0.001 ? 2 : 1, true) : '';

// Hücrenin düğmesi. b: blok, r: satır (kalemin adı ve biçimi oradan), c: sütun
export const izli = (o, t, b, r, c) => h('button', { class: 'izb' + (o.dz ? ' dz' : ''), 'aria-haspopup': 'dialog', onclick: e => { e.stopPropagation(); hide(); const at = e.currentTarget; if (win?.at === at) shut(true); else ac(at, o, b, r, c); } }, t);

function ac(at, o, b, r, c) {
  shut();
  const k = b.para?.[r._k] || 'big', ad = r.n?.v ?? r.n, birim = r._p ? tt('pay') : b.ccy, buyuk = v => h('div', { class: 'izv' }, tam(v, k), ' ', h('small', null, birim)), P = (...x) => h('p', null, x);
  const satir = (a, v, f) => h('tr', null, h('td', null, a), h('td', { class: 'r' }, tam(v, k)), h('td', { class: 'r mute' }, f)), icerik = [];
  if (o.h === 1) {
    const ds = o.b.map(i => b.belge[i]);
    icerik.push(buyuk(o.iz[0]), P(b.hesap?.[r._k] ? h('b', null, b.hesap[r._k], '. ') : null, tt('Bu sayı belgede tek satır olarak yazmaz, belgelerdeki rakamlardan hesaplandı.')));
    if (o.dz) icerik.push(h('table', null, h('tbody', null, satir(tt('İlk açıklanan rakamlarla'), o.iz[1], ''), satir(tt('Bugünkü hâliyle'), o.iz[0], fark(o.iz[1], o.iz[0])))));
    if (ds.length) icerik.push(P(tt('Belgeler: '), ds.slice(-5).flatMap((q, i) => [i ? ', ' : '', belge(q)])));
  } else {
    const son = o.iz[o.iz.length - 1], g = q => q[2] ?? q[0];
    icerik.push(buyuk(g(son)), h('table', null, h('tbody', null, o.iz.map((q, i) => satir(belge(b.belge[q[1]]), q[0], i ? fark(g(o.iz[i - 1]), g(q)) : '')))));
    if (o.iz.some(q => q[2] != null)) icerik.push(P(tt('Listede belgede yazan sayılar var; hisse sonradan bölündüğü için üstteki, bugünkü paya göre yazıldı.')));
    if (o.h === 2) icerik.push(P(tt('Belgede tek başına yazmaz: yılbaşından beri birikmiş iki toplamın farkıdır.'), ' ', tt('Çıkarılan toplamın belgesi: '), belge(b.belge[o.b])));
    icerik.push(P(h('span', { class: 'mute' }, o.dz ? tt('İlk satır ilk açıklanan, son satır bugünkü hâli.') : tt('İlk açıklandığından beri değişmedi.'))));
  }
  const box = h('div', { class: 'izk', role: 'dialog', 'aria-label': `${ad}, ${c.label}`, tabindex: -1 },
    h('div', { class: 'mh' }, h('b', null, ad), h('span', null, c.label), h('button', { class: 'ib', 'aria-label': tt('Kapat'), onclick: () => shut(true) }, '×')), icerik);
  box.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); shut(true); }
    else if (e.key === 'Tab') { const q = [...box.querySelectorAll('a,button')], i = q.indexOf(document.activeElement); e.preventDefault(); q[(i + (e.shiftKey ? -1 : 1) + q.length) % q.length].focus(); }
  });
  win = { at, box }; at.setAttribute('aria-expanded', 'true'); document.body.append(box);
  const a = at.getBoundingClientRect(), m = box.getBoundingClientRect();
  box.style.left = Math.max(6, Math.min(a.right - m.width, innerWidth - m.width - 6)) + 'px';
  box.style.top = (a.bottom + m.height > innerHeight - 6 ? Math.max(6, a.top - m.height - 3) : a.bottom + 3) + 'px';
  box.focus({ preventScroll: true });
}

// Uzun dönemli tablo en yeni sütunu göstererek açılır, pencere değişince de orada kalır; kullanıcı kaydırdıysa yeri korunur
export function sonda(root, st) {
  root.addEventListener('scroll', () => { if (root.isConnected) st.sx = root.scrollLeft >= root.scrollWidth - root.clientWidth - 2 ? undefined : root.scrollLeft; }, { passive: true });
  new ResizeObserver(() => { root.scrollLeft = st.sx ?? root.scrollWidth; }).observe(root);
}
