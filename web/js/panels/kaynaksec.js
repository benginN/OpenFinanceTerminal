// Ana ekranın başındaki "Veriler nereden gelsin?" adımı; parçanın kendisi web/js/ui/kaynaksec.js
import { secim } from '../ui/kaynaksec.js';

export function mount(el, data, bk) {
  secim(el, data, { bitti: () => { bk.panel.load(); if (data.yeni) bk.app.tur?.basla(); } });
  return { update() { /* seçim sürerken ekran yenilenirse işaretler durur */ } };
}
