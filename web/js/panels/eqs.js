// EQS ve EQBT'nin süzgeç düzenleyicisi: ölçütler cümleyle (istenirse formülle), huni, hazır ve kayıtlı taramalar; sonuç tablosunun üstündeki eylem çubuğu (cubuk).
// data.sina: geçmişte sınama; bugünkü sayılar, sütunlar ve kaydetme orada yoktur.
import { h, clear } from '../core/dom.js';
import * as F from '../core/fmt.js';
import { act } from '../core/net.js';
import { toast } from '../ui/toast.js';
import { menu } from '../ui/menu.js';
import { run } from '../ui/blocks.js';
import { tt } from '../core/dil.js';

export function mount(root, data, bk) {
  let D = data; const P = bk.panel, st = bk.state, go = q => P.setParam('q', q);
  const join = xs => xs.map(x => /\||(^|\s)(veya|or)(\s|$)/i.test(x) && !/^\(.*\)$/.test(x) ? `(${x})` : x).join(' & ');
  function draw() {
    const groups = {}; for (const f of D.fields) (groups[f.g] ||= []).push(f);
    const by = Object.fromEntries(D.fields.map(f => [f.id, f])), yab = !by.yab, acik = st.formul || !!D.err, options = no => Object.entries(groups).filter(([g]) => !no || g !== tt('Tanım')).map(([g, fs]) => h('optgroup', { label: g }, fs.map(f => h('option', { value: f.id, title: f.f || '' }, f.n))));
    const txt = h('input', { class: 'in grow', value: D.q, spellcheck: false, 'aria-label': tt('Süzgeç'), placeholder: tt('fk<10 & roe>20 & sektor=Bankacılık') });
    txt.addEventListener('keydown', e => { if (e.key === 'Enter') go(txt.value); });
    const fld = h('select', { class: 'in', 'aria-label': tt('Alan') }, options()), op = h('select', { class: 'in', 'aria-label': tt('Karşılaştırma') }, [['<', tt('küçük')], ['>', tt('büyük')], ['=', tt('eşit')], ['..', tt('arasında')]].map(([v, l]) => h('option', { value: v }, l))), val = h('input', { class: 'in', placeholder: tt('değer'), style: { width: '110px' }, 'aria-label': tt('Değer') });
    fld.value = by.fk ? 'fk' : 'rs3'; const hint = h('span', { class: 'mute' }, by[fld.value]?.f || '');
    fld.addEventListener('change', () => { const f = by[fld.value]; hint.textContent = f.f || (f.u === 'metin' ? tt('Örnek:') + ' ' + ({ sektor: yab ? tt('Teknoloji') : tt('Bankacılık'), endeks: yab ? 'SP500' : 'XU100', kod: yab ? 'NVDA' : 'THYAO', ad: yab ? 'bank' : tt('türk'), ulke: tt('Almanya'), kol: yab ? tt('Yarı iletken') : tt('Hava yolu') })[f.id] : ''); if (f.u === 'metin') op.value = '='; });
    const add = () => { const v = val.value.trim(); if (!v) return val.focus(); let t; if (op.value === '..') { const p = v.split(/\s*(?:\.\.|;|\s-\s|\sile\s|\s)\s*/).filter(Boolean); if (p.length !== 2) return toast(tt('Aralık için iki sayı yaz: 5 10'), 'bad'); t = `${p[0]} < ${by[fld.value].k} < ${p[1]}`; } else t = `${by[fld.value].k}${op.value}${by[fld.value].u === 'metin' && /\s/.test(v) ? `"${v}"` : v}`; go(join([...D.parts.map(p => p.q), t])); };
    val.addEventListener('keydown', e => { if (e.key === 'Enter') add(); });
    const name = h('input', { class: 'in', placeholder: tt('tarama adı'), style: { width: '150px' }, 'aria-label': tt('Tarama adı') });
    const save = () => act('screen_save', { name: name.value, q: D.q, cols: D.cols.join(','), m: D.m, u: D.u }).then(r => { toast(r.msg, 'good'); P.load(); }).catch(e => toast(e.message, 'bad'));
    const colsel = h('select', { class: 'in', 'aria-label': tt('Sütun ekle') }, h('option', { value: '' }, tt('Sütun ekle…')), options(true)); colsel.addEventListener('change', () => colsel.value && P.setParam('cols', [...new Set([...D.cols, colsel.value])].join(',')));
    clear(root).append(h('div', { class: 'eqs' },
      h('div', { class: 'fun' }, h('button', { class: 'bt', onclick: e => menu(e.currentTarget, [{ head: tt('Hazır taramalar') }, ...D.ready.map(r => ({ label: r.n, sub: r.d, run: () => go(r.q) })), ...(D.saved.length ? [{ sep: 1 }, { head: tt('Kayıtlı taramaların') }, ...D.saved.map(r => ({ label: r.n, sub: r.q, run: () => { P.st.p = { ...P.st.p, cols: r.cols || '', ...(r.m ? { m: r.m, u: r.u || '' } : {}) }; go(r.q); } }))] : [])]) }, tt('Taramalar ▾')),
        D.sina ? null : h('span', { class: 'mute' }, tt`${F.num(D.all, 0)} hisse`),
        D.parts.map((p, i) => h('span', { class: p.no ? 'chip no' : 'chip', 'data-tip': p.no || (D.sina ? p.q : tt`${p.q}: tek başına ${p.n} hisse geçiyor`) }, acik ? h('b', null, p.q) : [p.ad ? h('b', null, p.ad) : null, h('span', null, p.s)], D.sina ? null : h('span', { class: 'mute' }, tt`${p.left} kaldı`), h('button', { 'aria-label': tt('Ölçütü kaldır'), onclick: () => go(join(D.parts.filter((_, j) => j !== i).map(x => x.q))) }, '×'))),
        h('button', { class: 'lnk', 'aria-expanded': String(acik), onclick: () => { st.formul = !acik; draw(); if (st.formul) root.querySelector('.formul input').focus(); } }, acik ? tt('Cümleyle göster') : tt('Formülü göster'))),
      acik ? h('div', { class: 'efr formul' }, txt, h('button', { class: 'bt hot', onclick: () => go(txt.value) }, D.sina ? tt('Sına') : tt('Tara'))) : null,
      D.err ? h('div', { class: 'warn', role: 'alert' }, D.err) : null,
      h('div', { class: 'efr' }, fld, op, val, h('button', { class: 'bt', onclick: add }, tt('Ölçüt ekle')), hint),
      D.sina ? null : h('div', { class: 'efr' }, colsel, D.cols.map(k => h('span', { class: 'chip' }, by[k]?.n || k, h('button', { 'aria-label': tt('Sütunu kaldır'), onclick: () => P.setParam('cols', D.cols.filter(x => x !== k).join(',')) }, ' ×'))), h('span', { class: 'sp' }), name, h('button', { class: 'bt', onclick: save }, tt('Taramayı kaydet')),
        D.saved.length ? h('button', { class: 'lnk', onclick: e => menu(e.currentTarget, [{ head: tt('Silinecek tarama') }, ...D.saved.map(r => ({ label: r.n, run: () => act('screen_del', { id: r.id }).then(x => { toast(x.msg); P.load(); }) }))]) }, tt('Sil…')) : null)));
  }
  draw();
  return { update(d) { const busy = root.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName) && d.q === D.q && !d.err; D = d; if (!busy) draw(); }, destroy() {} };
}

// Sonuç listesinin eylemleri. x: blocks.js secici. Seçim yoksa düğmeler listenin tamamına, görünen sırayla uygulanır.
const COMP = 8, ALARM = 20;          // grafikte ayırt edilebilen çizgi; bir tıkla kurulacak en çok alarm
export function cubuk(root, x) {
  const D = x.data, bk = x.bk, syms = n => x.rows().slice(0, n).map(r => r.sym), many = x.n || x.all, ev = D.bist && !D.ev ? 'BIST' : D.ev;
  const freeze = () => run('donuk_new', { name: D.ad, syms: syms().join(','), q: D.q, m: D.m, u: D.u }, bk).catch(() => {});
  const bell = async (field, op, value) => { const ss = syms(ALARM); let ok = 0; for (const s of ss) try { await act('alert_new', { sym: s, field, op, value, repeat: '1' }); ok++; } catch (e) { toast(e.message, 'bad'); break; } if (ok) toast(tt`${ok} hisseye alarm kuruldu. Hepsi ALRT ekranında`, 'good'); };
  const list = l => run(l ? 'watch_add' : 'watch_new', l ? { id: l.id, syms: syms().join(',') } : { name: D.ad ? tt`Tarama: ${D.ad}` : tt('Tarama'), syms: syms().join(',') }, bk).catch(() => {});
  clear(root).append(
    x.n ? h('span', null, tt`${F.num(x.n, 0)} hisse seçili`, ' ', h('button', { class: 'lnk', onclick: x.clear }, tt('Seçimi bırak'))) : h('span', { class: 'mute' }, tt`Hisse seç ya da listenin tamamıyla (${F.num(x.all, 0)} hisse) sürdür:`),
    h('button', { class: 'bt hot', 'data-tip': tt('Listeyi bugünkü fiyatlarla saklar. Sonra endeksi geçip geçmediğini gösterir'), onclick: freeze }, tt('Dondur, bugünden izle')),
    h('button', { class: 'bt', 'data-tip': tt('Bu ölçütlerle geçmişte her çeyrek seçseydin ne olurdu'), onclick: e => bk.open(`EQBT ${ev} ${D.q}`, { split: e.metaKey || e.ctrlKey }) }, tt('Geçmişte sına')),
    h('button', { class: 'bt', onclick: e => bk.open('COMP ' + syms(COMP).join(' '), { split: e.metaKey || e.ctrlKey }) }, many > COMP ? tt`İlk ${COMP} hisseyi kıyasla` : tt('Kıyasla')),
    h('button', { class: 'bt', onclick: e => menu(e.currentTarget, [{ head: tt('Hangi listeye?') }, ...D.watch.map(l => ({ label: l.n, run: () => list(l) })), D.watch.length ? { sep: 1 } : null, { label: tt('Yeni liste'), run: () => list(null) }]) }, tt('İzlemeye al ▾')),
    h('button', { class: 'bt', onclick: e => menu(e.currentTarget, [{ head: many > ALARM ? tt`İlk ${ALARM} hisse için` : tt('Bu hisseler için') }, { label: tt('Bir günde %5 yükselince'), run: () => bell('pct', '>', 5) }, { label: tt('Bir günde %5 düşünce'), run: () => bell('pct', '<', -5) }, { label: tt('52 hafta dibini kırınca'), run: () => bell('dip', '<', '') }, D.bist ? { label: tt('Bilanço açıklanınca'), run: () => bell('bilanco', '~', '') } : null, { sep: 1 }, { head: tt('Tarama için') }, { label: tt('Listeye yeni hisse girince'), run: () => run('alert_new', { field: 'tarama', value: [D.ev, D.q].filter(Boolean).join(' '), repeat: '1' }, bk).catch(() => {}) }]) }, tt('Alarm kur ▾')));
}
