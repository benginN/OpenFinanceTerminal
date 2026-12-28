import { $, h } from '../core/dom.js';
export function toast(msg, tone = '', opt = {}) {
  const e = h('div', { class: 'to ' + tone, onclick: () => { e.remove(); opt.click?.(); } }, msg);
  $('#toasts').append(e);
  while ($('#toasts').childNodes.length > 5) $('#toasts').firstChild.remove();
  setTimeout(() => e.remove(), opt.ms || (tone === 'bad' ? 9000 : 4500));
}
