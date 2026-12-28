// Ağdaki başka cihazın ilk girişi.
import { post } from './core/net.js';
import { tt } from './core/dil.js';
const f = document.getElementById('g'), k = document.getElementById('k'), m = document.getElementById('h');
const bad = new URLSearchParams(location.search).get('hata');
if (bad) m.textContent = bad === 'cok' ? tt('Çok fazla yanlış deneme oldu. 10 dakika sonra yeniden dene.') : tt('Adresteki anahtar yanlış ya da yenilenmiş.');
f.addEventListener('submit', async e => {
  e.preventDefault(); m.textContent = '';
  try { await post('giris', { k: k.value }); location.replace('/'); } catch (x) { m.textContent = x.message + (x.hint ? '. ' + x.hint : ''); k.select(); }
});
k.focus();
