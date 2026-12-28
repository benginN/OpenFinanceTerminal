// Sürükleyerek sıralama. Klavyeyle sıralama çağıranın işidir (Shift+oklar, ↑ ↓ düğmeleri); sürüklemek yalnız ek yoldur.
// row: yatay sıra. grip: yalnız bu parçadan tutulur (dokunmatikte liste kaysın diye). done(eski, yeni) yer değiştiyse çağrılır.
export function sortable(box, sel, { row = false, grip = null, done }) {
  const all = () => [...box.querySelectorAll(sel)], at = e => row ? e.clientX : e.clientY;
  box.addEventListener('pointerdown', e => {
    const it = e.target.closest?.(sel); if (!it || e.button || (grip ? !e.target.closest(grip) : e.pointerType === 'touch')) return;
    const from = all().indexOf(it), start = at(e); let on = false;
    const move = v => {
      if (v.pointerId !== e.pointerId) return;
      if (!on) { if (Math.abs(at(v) - start) < 5) return; on = true; it.classList.add('sur'); }
      v.preventDefault();
      const rest = all().filter(x => x !== it), next = rest.find(x => { const r = x.getBoundingClientRect(); return at(v) < (row ? r.left + r.width / 2 : r.top + r.height / 2); });
      if (next) { if (next.previousElementSibling !== it) next.before(it); } else if (rest.length && rest.at(-1).nextElementSibling !== it) rest.at(-1).after(it);
    };
    const end = v => {
      if (v.pointerId !== e.pointerId) return;
      for (const [n, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) removeEventListener(n, f, true);
      if (!on) return;
      it.classList.remove('sur');
      const eat = c => { c.preventDefault(); c.stopPropagation(); }; addEventListener('click', eat, { capture: true, once: true }); setTimeout(() => removeEventListener('click', eat, true));          // bırakınca gelen tıklama öğeyi açmasın
      const to = all().indexOf(it); if (to !== from) done(from, to);
    };
    for (const [n, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) addEventListener(n, f, true);
  });
}
export const moved = (xs, from, to) => { const a = xs.slice(); a.splice(to, 0, ...a.splice(from, 1)); return a; };
