// Basılı fare düğmesi, parmak ve boşluk tuşu. Yeni veriyle çizim, basılan bırakılana kadar bekler: arada yenilenen düğme tıklamayı yutar, sürüklenen satır kaybolur.
let held = false, rest = [];
const free = () => { if (held) setTimeout(() => { held = false; for (const f of rest.splice(0)) f(); }); };          // tıklama olayı bırakmanın hemen ardından gelir, çizim ondan sonra
// Bırakma olayı her zaman gelmez: açılır liste fareyi kendine alır, kaydırma çubuğu haber vermez. Liste hiç sayılmaz; ötekilerde basılı olmayan farenin ilk hareketi ya da yazılan ilk harf yeter.
addEventListener('pointerdown', e => { held = !e.button && !e.target.closest?.('select'); }, true);
addEventListener('pointermove', e => { if (!e.buttons) free(); }, { capture: true, passive: true });
addEventListener('keydown', e => { if (e.key === ' ' && e.target.matches?.('button,[type=checkbox]')) held = true; else if (!/^(Control|Shift|Alt|Meta)$/.test(e.key)) free(); }, true);
for (const n of ['pointerup', 'pointercancel', 'keyup', 'contextmenu']) addEventListener(n, free, true);
addEventListener('blur', e => { if (e.target === window) free(); }, true);          // başka pencereye geçildi. Kutunun odağı yitirmesi de bu olayı verir, o bırakmak değildir
export const pressed = () => held;
// Bırakılınca biter; hiçbiri olmazsa 3 sn sonra
export const calm = () => held ? new Promise(r => { rest.push(r); setTimeout(r, 3000); }) : Promise.resolve();
