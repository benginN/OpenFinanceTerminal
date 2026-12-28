// Kişisel ekranların küçük parçaları: notları dışa aktarma; işlem, alarm ve izleme listesi formlarında sembol önerisi, para birimi ve kur.
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act, get } from '../core/net.js';
import { toast } from '../ui/toast.js';
import { tt } from '../core/dil.js';

export const mount = (el, data, bk) => data.form ? form(el, data, bk) : notes(el, data);

// Notları düz metin olarak indirir ya da panoya kopyalar.
function notes(el, data) {
  const save = () => {
    const a = h('a', { href: URL.createObjectURL(new Blob(['\ufeff' + data.text.replace(/\n/g, '\r\n')], { type: 'text/plain;charset=utf-8' })), download: `${data.name}-${F.today()}.txt` });
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  };
  const copy = () => navigator.clipboard.writeText(data.text).then(() => toast(tt('Panoya kopyalandı'), 'good'), () => toast(tt('Tarayıcı panoya yazmaya izin vermedi'), 'bad'));
  el.append(h('button', { class: 'bt', onclick: save }, data.label), ' ', h('button', { class: 'bt', onclick: copy }, tt('Kopyala')));
  return {};
}

let uid = 0;
// Sembol kutusunun altında kod ve ad önerisi. many: virgülle ayrılan kutuda yalnız son parça aranır.
function suggest(i, kinds, many, done) {
  const id = 'oneri' + ++uid, lab = i.parentElement;
  const box = h('div', { id, role: 'listbox', 'aria-label': tt('Sembol önerileri'), hidden: true, style: { position: 'absolute', top: '100%', left: 0, 'z-index': 50, width: 'max-content', 'min-width': '100%', 'max-width': 'min(520px,92vw)', 'max-height': '46vh', overflow: 'auto', background: 'var(--panel)', border: '1px solid var(--accent)', color: 'var(--ink)' } });
  let items = [], sel = -1, t = 0, ac = null, mine = false;
  const cut = () => many ? i.value.lastIndexOf(',') + 1 : 0;
  const close = () => { clearTimeout(t); ac?.abort(); items = []; sel = -1; paint(); };
  const pick = x => {
    const v = x.kind === 'EQ' || x.kind === 'INT' ? x.code : x.sym, a = i.value.slice(0, cut());        // aynı kod BIST'te de olabilir: LINK, US:LINK
    i.value = many ? (a ? a + ' ' : '') + v + ', ' : v;
    close(); mine = true; i.dispatchEvent(new Event('input', { bubbles: true })); mine = false; i.focus(); done?.();
  };
  function paint() {
    clear(box); box.hidden = !items.length; i.setAttribute('aria-expanded', String(!!items.length)); i.removeAttribute('aria-activedescendant');
    if (!items.length) return;
    const rows = items.map((x, n) => h('div', { class: 'ac', id: `${id}-${n}`, role: 'option', 'aria-selected': String(n === sel), onpointerdown: e => { e.preventDefault(); pick(x); } }, h('b', null, x.code), h('span', null, x.name), h('i', null, x.active ? x.tag : tt('işlem görmüyor'))));
    box.append(...rows); box.style.left = '0';
    const r = box.getBoundingClientRect(), p = (i.closest('.pb') || document.body).getBoundingClientRect();
    if (r.right > p.right - 6) box.style.left = Math.max(p.left + 6 - r.left, p.right - 6 - r.right) + 'px';
    if (sel >= 0) { i.setAttribute('aria-activedescendant', `${id}-${sel}`); rows[sel].scrollIntoView({ block: 'nearest' }); }
  }
  const look = async () => {
    const w = i.value.slice(cut()).trim(); ac?.abort(); ac = new AbortController();
    if (!w || /[\/*()]/.test(w)) return close();
    try { const r = await get('search', { q: w, k: kinds, n: 8 }, ac.signal); if (document.activeElement !== i) return; items = r.items; sel = -1; paint(); } catch (e) { if (e.name !== 'AbortError') close(); }
  };
  for (const [k, v] of [['role', 'combobox'], ['aria-autocomplete', 'list'], ['aria-expanded', 'false'], ['aria-controls', id]]) i.setAttribute(k, v);
  i.addEventListener('input', () => { if (mine) return; clearTimeout(t); t = setTimeout(look, 130); });
  i.addEventListener('blur', close);
  i.addEventListener('keydown', e => {
    if (!items.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); sel = (sel + (e.key === 'ArrowDown' ? 1 : sel < 0 ? 0 : -1) + items.length) % items.length; paint(); }
    else if (e.key === 'Enter' && sel >= 0) { e.preventDefault(); pick(items[sel]); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
  });
  lab.style.position = 'relative'; lab.append(box);
  return close;
}

// Yazılan sembolün hangi borsada ve hangi parayla olduğunu, o günün fiyatını ve kurunu formun altına yazar.
// Kur kutusu boşsa ya da içinde buradan yazılan değer duruyorsa o günün kuruyla dolar; elle yazılan kura dokunulmaz.
function form(el, data, bk) {
  const fm = el.previousElementSibling?.querySelector('form.fm'); el.hidden = true;
  if (!fm) return {};
  const q = n => fm.elements[n], sym = q('sym'), d = q('d'), fx = q('fx'), ccy = q('ccy'), val = data.form === 'alarm' ? q('value') : null;
  if (data.form === 'liste') return { destroy: suggest(q('syms'), data.k, true) };
  const line = h('div', { role: 'status', style: { 'flex-basis': '100%', color: 'var(--ink2)', 'font-size': '.92em', 'overflow-wrap': 'anywhere' } });
  const base = new Map(), auto = {}, price = val && /^Fiyat/.test(val.parentElement.firstChild.data);
  const name = (e, t) => { if (!e) return; const s = e.parentElement.firstChild; if (!base.has(e)) base.set(e, s.data.replace(/^Fiyat, [A-Z]{3}$/, tt('Fiyat'))); s.data = t(base.get(e)); e.setAttribute('aria-label', s.data); };
  // İmleç kutudaysa gelen öneri seçili durur: yazılan rakam onun yanına değil yerine geçer.
  const fill = (e, v) => { if (e && v != null && (!e.value || e.value === auto[e.name] || e.value === v)) { const yeni = e.value !== v; e.value = v; auto[e.name] = v; if (yeni && document.activeElement === e) e.select?.(); } };
  let seq = 0, gone = false;
  async function ask(why) {
    const s = sym?.value.trim() || '', n = ++seq;
    if (!s && !ccy) { line.textContent = ''; return; }
    let r;
    try { r = await act('tx_info', { sym: s, d: d?.value || '', px: q('px')?.value || '', ccy: ccy && !(s && why === 'sym') ? ccy.value : '', form: data.form }); } catch { return; }
    if (gone || n !== seq) return;
    clear(line); line.style.color = r.bad ? 'var(--warn)' : 'var(--ink2)';
    if (r.bad) { line.append(r.bad); return; }
    if (r.label && sym.value.trim() === s && s.includes(':')) sym.value = r.label;
    if (ccy && why === 'sym' && [...ccy.options].some(o => o.value === r.ccy)) ccy.value = r.ccy;
    const own = r.own === 'TL' ? '' : r.own;
    for (const k of ['px', 'amt', 'fee', 'tax']) name(q(k), t => own ? `${t}, ${own}` : t);
    if (q('fee') && r.fee != null) q('fee').placeholder = r.fee;
    if (price) { name(val, t => own ? `${t}, ${own}` : t); fill(val, r.last); }
    if (fx) { fx.parentElement.hidden = !own; if (!own) fx.value = ''; else { name(fx, () => tt`1 ${own} kaç TL`); fill(fx, r.fx); } }
    line.append(r.say);
    if (r.same?.length) line.append(tt(' · Aynı kod başka borsada: '), ...r.same.flatMap((x, j) => [j ? ', ' : '', h('button', { type: 'button', class: 'lnk', onclick: () => { sym.value = x.sym; sym.dispatchEvent(new Event('input', { bubbles: true })); ask('sym'); } }, x.n)]), '.');
  }
  const close = sym ? suggest(sym, data.k, false, () => ask('sym')) : null;
  sym?.addEventListener('change', () => ask('sym')); ccy?.addEventListener('change', () => ask('ccy'));
  for (const e of [d, q('px')]) e?.addEventListener('change', () => ask('d'));
  if (fx) fx.parentElement.hidden = !ccy || /^(TL|TRY)?$/.test(ccy.value);          // yabancı para çıkınca görünür; önce durup TL'de kaybolan kutu düğmeyi imlecin altından kaydırıyordu
  fm.append(line); ask(ccy ? 'ccy' : 'sym');
  return { destroy: () => { gone = true; close?.(); } };
}
