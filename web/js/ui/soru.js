// Kısa soru penceresi: ad sorar ya da onay ister. Esc ve Vazgeç hiçbir şey değiştirmez.
import { tell } from '../core/net.js';
import { h } from '../core/dom.js';
import { tt } from '../core/dil.js';

// label verilirse yazı kutusu çıkar. run(değer): kaydeden işlev; hata verirse pencere açık kalır ve nedenini yazar. name(değer): düğmenin o andaki adı
export function ask({ head, note, label, value = '', ok = tt('Tamam'), run, name }) {
  const at = document.activeElement;
  return new Promise(done => {
    let out = null;
    const i = label ? h('input', { class: 'in', value, maxlength: 24, spellcheck: 'false', autocomplete: 'off' }) : null, err = h('div', { class: 'fe', role: 'alert', hidden: true });
    const go = h('button', { class: 'bt go', type: 'submit' }, name ? name(value) : ok);
    i?.addEventListener('input', () => { err.hidden = true; if (name) go.textContent = name(i.value.trim()); });
    const send = async e => {
      e.preventDefault(); const v = i ? i.value.trim() : true; if (i && !v) { i.focus(); return; }
      go.disabled = true;
      try { if (run) await run(v); out = v; d.close(); } catch (x) { err.textContent = tell(x); err.hidden = false; go.disabled = false; i?.focus(); }
    };
    const d = h('dialog', { class: 'sor', 'aria-label': head, onclose: () => { d.remove(); at?.isConnected && at.focus?.(); done(out); } },
      h('form', { onsubmit: send }, h('b', null, head), note ? h('p', null, note) : null, i ? h('label', null, label, i) : null, err, h('div', { class: 'sob' }, h('button', { class: 'bt', type: 'button', onclick: () => d.close() }, tt('Vazgeç')), go)));
    document.body.append(d); d.showModal(); if (i) i.select(); else go.focus();
  });
}
