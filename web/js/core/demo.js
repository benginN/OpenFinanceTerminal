// Tanıtım sitesi: sunucu yok, yanıtlar önceden kaydedilmiş dosyalardan okunur (bt/arac/demo.py yazar). Programın kendisinde yüklenmez:
// yalnız dışa aktarılan index.html, window.BT_DEMO ile birlikte, modüllerden önce çağırır. fetch('/api/…') ve EventSource burada karşılanır, gerisi olduğu gibi çalışır.
(() => {
  const D = globalThis.BT_DEMO; if (!D) return;
  const SALT = 'This demo is read-only. Install it to use your own data.';
  const boz = t => String(t ?? '').trim().split(/\s+/).filter(Boolean).join(' '), fold = t => boz(t).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

  // İsteği dosyasına götüren ad: ilk değerinden farklı denetimler, ada göre sıralı. bt/arac/demo.py anahtar() ile aynı kural
  const deger = v => v == null ? '' : v === true ? '1' : v === false ? '0' : String(v);
  const farkli = (p, ilk) => Object.keys(p).filter(k => deger(p[k]) !== (ilk[k] ?? '')).sort();
  const anahtar = (p, ilk) => farkli(p, ilk).map(k => `${k}=${deger(p[k])}`).join('&');

  // Yazılandan sembol: tam kod, sonra adın başı. semb: [[sembol, kod, ad, etiket, tür]]
  function bul(semb, t) {
    const q = fold(t); if (!q) return null;
    return semb.find(x => fold(x[0]) === q) || semb.find(x => fold(x[1]) === q) || (q.length > 2 && semb.find(x => fold(x[2]).startsWith(q))) || null;
  }
  function ara(semb, t, n = 12, tur = null) {
    const q = fold(t); if (!q) return [];
    const puan = x => { const k = fold(x[1]), a = fold(x[2]); return k === q ? 0 : k.startsWith(q) ? 1 : a.startsWith(q) ? 2 : a.split(/[\s/]+/).some(w => w.startsWith(q)) ? 3 : q.length > 2 && a.includes(q) ? 4 : 9; };
    return semb.filter(x => !tur || tur.includes(x[4])).map((x, i) => [puan(x), i, x]).filter(x => x[0] < 9).sort((a, b) => a[0] - b[0] || a[1] - b[1]).slice(0, n).map(x => x[2]);
  }
  // "why did {s} fall" gibi sözler: {s} yerine herhangi bir şirket
  function soz(liste, semb, t) {
    const q = fold(t).replace(/[?.!]+$/, '');
    const hazir = liste.find(x => x[0] === q); if (hazir) return { fn: hazir[1], s: hazir[2], a: hazir[3] };          // "gold price" altındır, Goldwick değil
    for (const [k, fn, s, a] of liste) {
      if (!k.includes('{s}')) continue;
      const [on, son] = k.split('{s}'); if (q.length <= on.length + son.length || !q.startsWith(on) || !q.endsWith(son)) continue;
      const x = bul(semb, q.slice(on.length, q.length - son.length)); if (x) return { fn, s: s.replace('{s}', x[0]), a };
    }
    return null;
  }
  D.ic = { anahtar, bul, ara, soz };
  if (typeof document === 'undefined') return;                          // sınama yalnız yukarıdaki kuralları çalıştırır

  // Saat örnek piyasanın son gününde durur ve oradan akar: site ne zaman açılırsa açılsın "bugün" aynıdır
  const Asil = Date, t0 = performance.now();
  globalThis.Date = class Date extends Asil { constructor(...a) { if (a.length) super(...a); else super(globalThis.Date.now()); } static now() { return Math.round(D.an + performance.now() - t0); } };

  const asil = globalThis.fetch.bind(globalThis), eldeki = new Map();
  async function ac(r) {
    if (!r.ok) throw new Error(r.status);
    const b = await r.arrayBuffer(), u = new Uint8Array(b);
    return u[0] === 0x1f && u[1] === 0x8b ? new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'))).text() : new TextDecoder().decode(b);
  }
  // Metin saklanır, her isteyen kendi kopyasını alır: ekranlar gelen veriyi değiştirebiliyor
  const oku = yol => { if (!eldeki.has(yol)) { if (eldeki.size > 120) eldeki.delete(eldeki.keys().next().value); eldeki.set(yol, asil('./veri/' + yol + '.bin').then(ac).catch(e => { eldeki.delete(yol); throw e; })); } return eldeki.get(yol).then(JSON.parse); };
  // {"$": ad}: birçok ekranda aynı olan büyük parça kendi dosyasındadır
  const tam = async x => { if (!x || typeof x !== 'object') return x; if (x.$) return oku('p/' + x.$); await Promise.all(Object.keys(x).map(async k => { const v = x[k]; if (v && typeof v === 'object') x[k] = await tam(v); })); return x; };
  // Turun son adımı: burada görülenin uydurma olduğu, gerçeğinin nasıl kurulacağı
  const SON_ADIM = { ad: '6. Now get the real one', s: 'Every company and price in this demo is invented, because most data sites do not allow their prices to be republished. The installed program is the same terminal with real data, downloaded straight to your own computer. It is free, needs no account, and takes about 5 minutes to set up.', url: D.depo + '#start-in-three-steps', l: 'Open the step-by-step guide on GitHub', cmd: 'TOP' };
  const ana = oku('boot');
  let ayar = null, V = null;
  const hazir = ana.then(v => { V = v; if (v.boot.tur?.length) v.boot.tur[v.boot.tur.length - 1] = { ...v.boot.tur.at(-1), ...SON_ADIM }; ayar = { ...v.boot.settings }; try { Object.assign(ayar, JSON.parse(sessionStorage.getItem('oft.demo') || '{}')); } catch { /* yer yok */ } });

  // Altı adımlık tur ilk gelişte kendiliğinden başlar; belirli bir ekranın adresiyle gelene ve yazdırmaya karışmaz
  const basla = n => { const b = globalThis.bt; if (b?.tur && b.ws?.active?.doc) return b.tur.basla(); if (n) setTimeout(basla, 200, n - 1); };
  try { if (!location.hash && !location.search && !localStorage.getItem('oft.demo.tur')) { localStorage.setItem('oft.demo.tur', '1'); addEventListener('load', () => setTimeout(basla, 600, 50)); } } catch { /* yer yok: tursuz açılır */ }

  const YOKTU = 'Not in the demo. Install it to use this.';
  const soyle = m => import('../ui/toast.js').then(t => t.toast(m, '', { ms: 7000 }));
  const dedi = new Set(), birKez = (k, m) => { if (!dedi.has(k)) { dedi.add(k); soyle(m); } };
  const REPO = { url: D.depo, l: 'OpenFinanceTerminal on GitHub' };

  // Kaydı olmayan ekran: neden yok, nereye gidilebilir
  let sonYol = null;
  function yokEkran(f, s, x) {
    const git = (c, n) => ({ cmd: c, code: c.replace(/^US:/, ''), name: n }), ad = f.title || f.code, orn = ORN(), u = x?.[4] === 'US', d = { fn: f.code, title: ad, grp: f.grp, sub: '', controls: [], src: [], warn: [], topics: [], refresh: 86400 };
    let msg = YOKTU, hint = ['The demo plays back a fixed set of recorded screens: ', REPO], items = [git('TOP', 'Home'), git('HELP', 'Help')];
    if (V.yok.includes(f.code)) { msg = `${ad} is not part of the demo`; hint = ['It needs live or local market data that the invented sample market does not have. It works in the installed program: ', REPO]; }
    else if (s && !x && (f.kinds || f.opt)) { msg = `“${s}” is not in the sample market`; hint = ['The companies here are invented. Real tickers work once you install it: ', REPO]; items = V.dolu.slice(0, 4).map(k => git('US:' + k, V.semb.find(y => y[1] === k)?.[2] || '')); }
    else if (u && !V.dolu.includes(x[1])) { msg = `${ad} is not recorded for ${x[2]}`; hint = [`Every company here has a summary, a chart and financials; every other screen is recorded for ${V.dolu.length} companies, ${V.dolu.slice(0, 4).join(', ')} among them. The installed program has no such limit: `, REPO]; items = [...V.hep.map(k => git(`${x[0]} ${k}`, V.boot.fns.find(q => q.code === k)?.title || k)), git(`US:${orn} ${f.code}`, ad)]; }
    d.error = { kind: 'demo', msg, hint, items };
    if (x) d.sym = { sym: x[0], code: x[1], name: x[2], kind: x[4], tag: x[3], ccy: 'USD', sector: null };
    if (sonYol && sonYol.s === (x?.[0] || '')) d.yol = { ...sonYol.y, sekme: (sonYol.y.sekme || []).map(({ on, ...q }) => q.code === f.code ? { ...q, on: 1 } : q) };
    return d;
  }

  // Bir ekran isteği. son: aynı ekranın bir önceki denetimleri; iki seçenek birden değişmişse en son değişen gösterilir
  const son = new Map();
  async function ekran(kod, p) {
    const f = V.boot.fns.find(x => x.code === kod) || { code: kod, title: kod }, sembollu = f.kinds || f.opt, coklu = sembollu && boz(p.s).includes(' ') && !bul(V.semb, p.s), x = sembollu && p.s ? bul(V.semb, coklu ? boz(p.s).split(' ')[0] : p.s) : null, s = !sembollu ? '' : x ? x[0] : boz(p.s).toUpperCase(), a = boz(p.a).toLowerCase();
    if (f.kinds && !s) return ekran(kod, { ...p, s: ORN() });          // sembolsüz istenen şirket ekranı örnek şirketle açılır
    let q = { ...p }; delete q.s; delete q.a;
    if (coklu && x) birKez('coklu', 'The demo opens one company at a time here. Install it to choose your own list.');
    if (!V.ekran.includes(kod)) return yokEkran(f, s, x);
    const M = await oku(kod), yer = s + '|' + a; let b = M.b[yer], v = M.v[yer], hedef = yer;
    if (!b && a) {                                                    // ek sözler denetimlerin seçenekleriyse ("MOST m3") ekran onlarla açılır
      const t = M.b[s + '|']; if (t) { const d = await tam(await oku('d/' + t[0])), kalan = a.split(' ').filter(w => !(d.controls || []).some(c => { const o = (c.options || []).find(o => fold(o[0]) === w || fold(o[1]) === w); if (o) q[c.id] = o[0]; return o; })); if (!kalan.length) { b = t; hedef = s + '|'; v = M.v[hedef]; } }
    }
    if (!b) return yokEkran(f, s, x);
    const ilk = M.ilk[b[1]], k = anahtar(q, ilk), once = son.get(kod + hedef) || {}; let ad = !k ? b[0] : v?.[k], ver = q;
    if (!ad) {
      const ks = farkli(q, ilk), yeni = ks.filter(i => deger(q[i]) !== deger(once[i] ?? ilk[i])), bir = [...yeni, ...ks].find(i => v?.[`${i}=${deger(q[i])}`]);
      ad = bir ? v[`${bir}=${deger(q[bir])}`] : b[0]; ver = bir ? { [bir]: q[bir] } : {};
      if (bir && ks.length > 1) birKez('iki', 'The demo changes one option at a time. Install it to combine them.');
      else birKez(kod + k, YOKTU);
    }
    son.set(kod + hedef, ver);
    const d = await tam(await oku('d/' + ad));
    if (ver !== q) d.p = { ...Object.fromEntries(Object.keys(q).map(i => [i, ilk[i] ?? ''])), ...d.p, ...ver };          // panel, gerçekten gösterilen seçenekleri taşısın
    if (hedef !== yer) d.a = '';
    if (d.yol) sonYol = { s: d.sym?.sym || '', y: d.yol };
    return d;
  }

  // Komut kutusu: sunucunun anladığının özeti. Ayrıştırma cmd.js'in kendi kuralıdır
  const ORN = () => V.boot.settings.ev?.hisse || V.dolu[0], ekranAd = c => V.boot.fns.find(x => x.code === c);
  function coz(t, cur) {
    const z = soz(V.soz, V.semb, t); if (z) return z;
    const q = globalThis.bt.cmd.parse(t); if (!q) return null;
    if (!q.fn) { const x = bul(V.semb, q.s); return x ? { fn: 'DES', s: x[0], a: '' } : null; }
    const f = ekranAd(q.fn); if (!f?.kinds && !f?.opt) return q;
    if (q.s) { const x = bul(V.semb, q.s); return { ...q, s: x ? x[0] : q.s }; }
    return { ...q, s: q.s ?? (f.kinds ? cur || 'US:' + ORN() : cur || '') };
  }
  function komut(p) {
    const t = boz(p.t), q = coz(t, p.s), oneri = [], ek = (cmd, code, name, tag) => { if (!oneri.some(x => x.cmd === cmd)) oneri.push({ cmd, code, name, tag }); };
    const xs = ara(V.semb, q && q.s && !q.a && !ekranAd(t.toUpperCase()) ? t : t.split(' ')[0], 6);
    if (p.ara && q) { const x = V.semb.find(y => y[0] === q.s), f = ekranAd(q.fn); ek(t, q.fn === 'DES' && x ? x[1] : f?.kod || q.fn, [x?.[2], q.fn === 'DES' && x ? '' : f?.title].filter(Boolean).join(' · '), 'Enter'); }
    if (!p.ara && q) return q;
    for (const x of xs) if (x[0] !== q?.s) ek(x[0] + ' DES', x[1], x[2], x[3]);
    if (q?.fn === 'DES' && q.s) for (const c of V.semb.find(y => y[0] === q.s)?.[4] === 'US' ? ['GP', 'FA', 'RV', 'ERN', 'N'] : ['GP', 'HP']) ek(`${q.s} ${c}`, c, ekranAd(c)?.title || '', V.semb.find(y => y[0] === q.s)?.[1] || '');
    const kod = f => f.kod || f.code;                                  // görünen kod: NEDEN değil WHY
    // Yarım kalmış söz: "what happens if ra" → "what happens if rates rise". Şirket isteyenler örnek şirketle tamamlanır
    const y = fold(t); if (!q && y.length > 2) for (const [k, fn] of V.soz) { const [on] = k.split('{s}'); if (oneri.length < 6 && on && (on.startsWith(y) || k !== on && y.startsWith(on))) { const c = k.replace('{s}', ORN().toLowerCase()); ek(c, kod(ekranAd(fn) || { code: fn }), c, ''); } }
    const w = fold(t.split(' ').at(-1)); if (w) for (const f of V.boot.fns) if (oneri.length < 11 && f.code !== q?.fn && !V.yok.includes(f.code) && (fold(f.code).startsWith(w) || fold(f.kod).startsWith(w) || w.length > 2 && (fold(f.title).split(' ').some(y => y.startsWith(w)) || f.alias.some(y => fold(y).startsWith(w))))) ek((f.kinds && p.s ? p.s + ' ' : '') + f.code, kod(f), f.title, '');
    if (q) return { items: oneri.slice(0, 11) };
    if (p.ara && oneri.length) return { items: oneri };          // yazarken: tamamlanabilecek bir şey varken "anlaşılmadı" denmez
    ek('HELP', 'HELP', 'What can I type here?', '');
    return { msg: `“${t}” is not in the demo`, hint: `The sample companies are invented. Try ${V.dolu.slice(0, 3).join(', ')}, or a screen code such as MOST.`, items: oneri };
  }

  // Yalnız görünüşü ilgilendiren ayarlar oturum boyunca çalışır; sunucuda hesap değiştirenler salt okunur
  const GORUNUS = new Set(['theme', 'accent', 'colors', 'font', 'density', 'tabs', 'home', 'start', 'start_cmds', 'start_layout', 'ribbon_on', 'ribbon_speed', 'favs', 'keys', 'layouts', 'cols', 'gp_type', 'gp_range']);
  const sakla = p => { Object.assign(ayar, p, p.cols ? { cols: Object.fromEntries(Object.entries({ ...ayar.cols, ...p.cols }).filter(x => x[1])) } : {}); try { sessionStorage.setItem('oft.demo', JSON.stringify(Object.fromEntries([...GORUNUS].filter(k => k in ayar).map(k => [k, ayar[k]])))); } catch { /* yer yok */ } };
  function yaz(ad, b) {
    if (ad === 'ws' || ad === 'do/draw' || ad === 'do/saat') return { ok: true };          // düzen ve çizimler bu sayfada durur
    if (ad === 'do/settings' && Object.keys(b).every(k => GORUNUS.has(k)) || ad === 'do/ayar_geri') { const eski = Object.fromEntries(Object.keys(b.old || b).map(k => [k, ayar[k]])); sakla(b.old || b); return { ok: true, s: ayar, old: eski, warn: '' }; }
    if (ad === 'do/ayar_sifirla') { const eski = Object.fromEntries([...GORUNUS].map(k => [k, ayar[k]])); sakla(Object.fromEntries([...GORUNUS].map(k => [k, V.boot.settings[k]]))); return { ok: true, s: ayar, old: eski, msg: 'Personal settings are back to their defaults', warn: '' }; }
    return null;
  }
  async function cevap(yol, p, o) {
    await hazir;
    if (o?.method === 'POST') return yaz(yol, JSON.parse(o.body || '{}'));
    if (yol === 'boot') return { ...V.boot, settings: ayar };
    if (yol === 'ayar') return ayar;
    if (yol === 'status') return { ...V.boot.status, now: Date.now() / 1000 };
    if (yol === 'ribbon') return V.ribbon;
    if (yol === 'komut') return komut(p);
    if (yol === 'search') return { q: p.q, items: ara(V.semb, p.q, +p.n || 12, p.k ? p.k.split(',') : null).map(x => ({ sym: x[0], code: x[1], name: x[2], tag: x[3], kind: x[4], active: true })) };
    if (yol.startsWith('fn/')) return ekran(decodeURIComponent(yol.slice(3)), p);
    return null;
  }
  globalThis.fetch = async (url, o) => {
    if (typeof url !== 'string' || !url.startsWith('/api/')) return asil(url, o);
    const u = new URL(url, 'http://demo'); let v, kod = 200;
    try { v = await cevap(u.pathname.slice(5), Object.fromEntries(u.searchParams), o); if (!v) { if (o?.method === 'POST') salt(); kod = 403; v = { error: { msg: SALT, hint: '' } }; } } catch (e) { console.warn(e); kod = 503; v = { error: { msg: 'This part of the demo could not be loaded', hint: 'Check your connection and try again.' } }; }
    if (o?.signal?.aborted) throw new DOMException('', 'AbortError');
    return { ok: kod === 200, status: kod, json: async () => v };
  };
  // Yazma isteği geri çevrilince söylenir; ekran hatayı kendi bildirimiyle gösterdiyse ikinci kez yazılmaz
  const salt = () => setTimeout(() => { if (![...document.querySelectorAll('#toasts > *')].some(e => e.textContent === SALT)) soyle(SALT); }, 150);
  // Olay akışı: bağlı görünür, haber gelmez
  globalThis.EventSource = class { constructor() { this.readyState = 1; this.d = {}; setTimeout(() => this.d.hello?.({ data: '{"web":"demo"}' }), 0); } addEventListener(n, f) { this.d[n] = f; } close() { this.readyState = 2; } };
})();
