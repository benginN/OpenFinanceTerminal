// Ekranın kendi yardımı: panelin sağında açılır. Geniş panelde içeriği yana iter, dar panelde üstünü örter. Metinler bt/fn/yardim.py içindedir.
import { h, clear, icon, IC } from '../core/dom.js';
import { get } from '../core/net.js';
import * as blocks from './blocks.js';
import { tt } from '../core/dil.js';

export class Help {
  constructor(panel) {
    this.p = panel; this.from = document.activeElement; const fn = panel.st.fn, open = this.open = (cmd, o) => panel.open(cmd, o);
    this.body = h('div', { class: 'hgv' }, h('div', { class: 'sk0' }), h('div', { class: 'sk0', style: { width: '60%' } }));
    this.t = h('b', null, fn);
    this.el = h('aside', { class: 'hp', role: 'complementary', 'aria-label': tt('Ekran yardımı'), tabindex: -1, onkeydown: e => { if (e.key === 'Escape') { e.stopPropagation(); this.close(); } } },
      h('div', { class: 'hh' }, this.t, h('span', { class: 'sp0' }), blocks.link({ open }, 'HELP', tt('Bütün rehber')), h('button', { class: 'ib', 'data-tip': tt('Kapat (Esc)'), 'aria-label': tt('Yardımı kapat'), onclick: () => this.close() }, icon(IC.close))), this.body);
    panel.el.append(this.el); panel.el.classList.add('hv'); panel.help = this; panel.drawHead(); this.el.focus({ preventScroll: true }); this.fill();
  }
  // Örnekler ve satırların sırası açık sembole göredir: yardım açıkken sembol değişirse yeniden alınır
  fill() {
    const panel = this.p, fn = panel.st.fn, s = this.s = panel.doc?.sym?.sym || '';
    get('fn/HELP', { a: fn, s }).then(d => {
      if (panel.help !== this || this.s !== s) return;
      clear(this.t).append(d.title || fn); clear(this.body).append(...blocks.all(d.error ? [{ t: 'note', text: d.error.msg, tone: 'bad' }] : d.blocks, { open: this.open, states: {}, panel, app: panel.app }));
    }).catch(e => clear(this.body).append(h('div', { class: 'nt bad' }, e.message)));
  }
  // Panel darsa yardım ekranı örter; açılan komutun sonucu görünsün diye kapanır
  get over() { return this.el.offsetWidth > this.p.el.clientWidth * .6; }
  close(back = true) {
    this.p.help = null; this.el.remove(); this.p.el.classList.remove('hv'); this.p.drawHead();
    if (back) (this.from?.isConnected && this.from !== document.body ? this.from : this.p.head.querySelector('.qm') || this.p.body).focus({ preventScroll: true });
  }
}
