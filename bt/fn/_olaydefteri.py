"""ABD'ye bildirim veren şirket: ERN'de bilançodan sonra fiyat, KAP'ta olay defteri, OLAY'da olay türlerinin sayımı. Hesaplar bt/model/olaydefteri.py'dedir.

New York'ta da işlem gören yabancı şirket aynı ekranları kendi borsasının koduyla açar. ABD'ye bildirim vermeyen şirkette bu bölümler hiç görünmez ya da yerine ne açılabileceği yazar.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import cal, tr
from ..core.errors import FetchError, NoData, Slow
from ..model import borsa, edgar, etf, ev, inst, kiyas, olaydefteri as O, stats
from . import _sec, lookup
from . import ui as U
from ._ortak import ago, incoming

IKI, SERT = 5.0, 3.0            # yazı tura olasılığı bunun üstündeyse yön için sayı az denir; olağan gününün bu katını aşan hareket sert sayılır


def _saat(ts: float) -> str:
    return f"{edgar.yerel(ts):%H:%M}"


def _senin(ts: float) -> str:
    """Kullanıcının kendi saatiyle an; New York'la aynıysa boş"""
    x, k = edgar.yerel(ts), ev.saat(t=dt.datetime.fromtimestamp(ts, dt.timezone.utc))
    return "" if x.utcoffset() == k.utcoffset() else f"Senin saatinle {tr.day(tr.ymd(k))} {k:%H:%M}"


def _donem(d: int) -> str:
    """Çeyreğin adı mali tablolardaki gibi: 1 Nisan'da biten çeyrek orada mart çeyreğidir"""
    x = tr.ymd(tr.to_date(d) - dt.timedelta(days=7)) if d and d % 100 <= 7 else d
    return f"{x // 10000}/{x // 100 % 100:02d}" if d else ""


def _bekle(e: Exception, ne: str) -> List[dict]:
    """Liste ya da fiyat daha gelmediyse bölümün yerine yazılanlar"""
    return [U.note(f"{ne} SEC'ten alınıyor; gelince bu bölüm kendiliğinden dolar.")] if isinstance(e, Slow) else _sec.kapi(e, ne)


def _kiyas(r: dict) -> str:
    return kiyas.name(r) or "endeks"


# --- ERN --------------------------------------------------------------------------------------------------------------------
def tepki_bolumu(c, sonraki: Optional[dict] = None) -> Tuple[List[dict], List[dict], bool]:
    """(cevap cümlesi, bölümün blokları, bilanço günleri biliniyor mu). sonraki: sıradaki bilanço {er_d, …}"""
    ne = "Geçmiş bilançoların açıklanma günleri"
    if not edgar.cik(c.sym):
        return [], [], False
    try:
        s = edgar.sirket(c.sym, 6)
        assert s is not None
        c.meta(s.meta)
        if O.disli(s):
            return [], [U.note(f"{c.code} ABD'ye yabancı şirket formuyla (6-K) bildirim veriyor. Bu formda konu yazılmaz; hangi bildirimin bilanço olduğu güvenle ayrılamadığı için geçmiş bilançolardan sonraki fiyat hareketi burada hesaplanmıyor. Bildirimlerin kendisi: `{c.sym} KAP`.")], False
        t = O.tepki(c.sym, 6)
    except FetchError as e:
        return [], _bekle(e, ne), False
    if not t or not t["rows"]:
        return [], [U.note("Şirketin kayıtlarında bilanço açıklaması yok: ya borsaya yeni girdi ya da sonuçlarını ayrı bir bildirimle duyurmuyor.")], False
    incoming(c)
    z, k, xs = t["ozet"], _kiyas(c.r), t["rows"]
    son, u = xs[0], t["olagan"]
    bas: List[dict] = []
    if O.cumle(t):
        d = (sonraki or {}).get("er_d")
        ileri = f" Sıradaki bilanço {tr.day(d)} günü bekleniyor; geçmişine göre o gün {tr.pct(z['ort'], 1)} dolayında bir oynama olağan sayılır." if d else ""
        y = U.yorum(O.cumle(t) + ileri)
        bas += [y] if y else []
    if not z:
        return bas, [U.note("Bilanço günleri biliniyor ama o günlerin fiyatı kaynakta yok.")], True
    kutu = U.tiles([
        ("Son bilançonun tepkisi", son["r1"], "pct", f"{k} endeksine göre {tr.pct(son['x1'], 1, True)}", "str", f"{tr.day(son['gun'])} günü, {O.SAAT[son['saat']]} açıklandı") if son["r1"] is not None else ("Son bilançonun tepkisi", "bekleniyor", "str", "ilk kapanış daha gelmedi", "str"),
        ("Bilançoda ortalama hareketi", z["ort"], "pc", f"olağan günü {tr.pct(u, 1)}" if u else None, "str", f"Son {z['n']} açıklamanın ilk günündeki değişimlerin büyüklüğü, yönüne bakmadan. Olağan gün: son {O.YIL} yılın ortanca günlük değişimi"),
        ("Yükseldiği", f"{z['art']} / {z['n']}", "str", f"{z['dus']} kez düştü", "str", "Açıklamanın ilk işlem gününde hissenin yükseldiği kez"),
        ("En sert yükseliş", z["hi"], "pct", _gunu(xs, z["hi"]), "str") if z["hi"] > 0 else None, ("En sert düşüş", z["lo"], "pct", _gunu(xs, z["lo"]), "str") if z["lo"] < 0 else None])
    q = [x for x in xs if x["r1"] is not None][::-1]
    ad = lambda x: _donem(x["donem"]) + (" ön duyuru" if x["tur"] == "on" else "")
    neden = lookup("NEDEN")
    g = U.bars("Açıklamanın ilk gününde hisse", [ad(x) for x in q], [{"name": "Değişim", "v": [x["r1"] for x in q], "color": 1}], f="pct", sign=True, h=230, labels=False, refs=[(z["ort"], "ortalama hareketi"), (-z["ort"], "ortalama hareketi")], tips=[[("Açıklandı", tr.day(x["gun"])), (f"{k} farkı", tr.pct(x["x1"], 1, True))] for x in q],
               cmds=[f"{c.sym} NEDEN d={x['d']}" for x in q] if neden else None)
    sat = []
    for n in O.ADIM:
        a, b = O.ozet(x[f"r{n}"] for x in xs), O.ozet(x[f"x{n}"] for x in xs)
        if a and a["n"] > 2:
            sat.append({"n": f"{n}. gün", "k": f"{a['art']} / {a['n']}", "ort": a["ort"], "med": a["med"], "x": b["med"] if b else None, "hi": a["hi"], "lo": a["lo"]})
    m = max(z["art"], z["dus"])
    p = O.yazi_tura(m, z["n"])
    not_ = (f"Yönü tahmin etmek için sayı az: {z['n']} kez atılan yazı turada da {m} ya da daha çoğunun aynı gelme olasılığı {tr.pct(p, 0)}." if p > IKI else f"Bu kadar tek yönlü bir dizi rastlantıyla zor çıkar (olasılığı {tr.pct(p, 1)}), yine de gelecek için söz değildir.") if z["n"] >= O.AZ else "Az sayıda açıklama: tek bir gün ortalamayı çok değiştirir."
    ozet = U.table("Tepkinin özeti", [U.col("n", "Süre"), U.col("k", "Yükselen", al="r", tip="Bilançodan önceki son kapanışın üstünde kaldığı açıklamalar"), U.col("ort", "Ortalama hareket", "pc", tip="Yönüne bakmadan değişimin büyüklüğü"), U.col("med", "Ortanca", "pct", tip="Ortadaki açıklamanın sonucu, yönüyle"), U.col("x", f"{k} farkı", "pct", tip="Endekse göre farkın ortancası"), U.col("hi", "En iyi", "pct", nm=True), U.col("lo", "En kötü", "pct", nm=True)], sat, nosort=True, search=False, csv=False, note=not_)
    rows = [dict({a: x[a] for a in ("o", "r1", "x1", "r5", "x5", "r20", "x20")}, d=x["gun"], t=U.cell(f"{_saat(x['ts'])} · {O.SAAT[x['saat']]}", _senin(x["ts"])),
                 p=U.cell(_donem(x["donem"]) + " · ön duyuru", "Asıl bilançodan önce yapılan duyuru; çoğu kez beklentinin değiştiğini haber verir", "warn") if x["tur"] == "on" else _donem(x["donem"]), b=U.cell("8-K", url=x["url"])) for x in xs]
    cols = [U.col("d", "Açıklandı", "date", al="l"), U.col("t", "New York saati", nm=True), U.col("p", "Dönem"), U.col("o", "Önceki 5 gün", "pct", tip=f"Açıklamadan önceki beş işlem gününde {k} endeksine göre fark", nm=True)]
    cols += [U.col(a + str(n), ad_, "pct", top=f"{n}. gün", tip=tip, nm=a == "r" and n > 1) for n in O.ADIM for a, ad_, tip in (("r", "Getiri", "Açıklamadan önceki son kapanıştan o günün kapanışına, temettü hariç"), ("x", "Endeks farkı", f"Aynı sürede {k} endeksinin getirisinden farkı"))]
    ek = (f" {tr.fmt(t['ara'], 0)} kez de çeyrek ortasında sonuç duyurdu; onlar sayılmadı." if t["ara"] else "") + ("" if t["tam"] else " Şirketin daha eski bildirimleri elimizde yok; liste bu yüzden kısa.")
    tab = U.table("Bilanço günleri ve ardından fiyat", cols + [U.col("b", "Belge", csv=False)], rows, nosort=True, search=False, limit=8,
                  note="Kapanıştan sonra gelen bilançoyu ertesi işlem günü fiyatlar. Saat, bildirimin SEC'e ulaştığı andır; basın duyurusu ondan önce çıkmış olabilir, o zaman tepkinin bir bölümü önceki güne düşer." + ek + (f" Bütün bildirimler: `{c.sym} KAP`." if c.r["kind"] in inst.STOCKS else ""))
    return bas, [kutu, U.row(g, ozet), tab], True


def _gunu(xs: Sequence[dict], v: float) -> str:
    x = next(x for x in xs if x["r1"] == v)
    return tr.day(x["gun"])


YAKIN = 8                       # listede en az bu kadar şirket olsun diye pencere 7 günden 30 güne kadar açılır


def hafta(c, p, gel: Sequence[tuple], satir) -> List[dict]:
    """Yakında bilanço açıklayacaklar, kendi geçmişindeki ortalama harekete göre sıralı: [cevap cümlesi, tablo]. gel: (gün, -piyasa değeri, kod, alanlar); satir: listenin ortak sütunları."""
    now = tr.to_date(cal.today())
    uzak = lambda t: (tr.to_date(t[0]) - now).days
    pen = next((n for n in (7, 14, 21, 30) if sum(uzak(t) < n for t in gel) >= YAKIN), 30)
    xs = [t for t in gel if uzak(t) < pen]
    if not xs:
        return []
    T = O.hazirlar([p.sym(k) for _, _, k, _ in xs])
    rows, kes = [], sorted(xs, key=lambda t: t[1])
    for d, _, k, x in sorted(kes, key=lambda t: -T[p.sym(t[2])]["ozet"]["ort"] if p.sym(t[2]) in T else 0):
        t = T.get(p.sym(k))
        z = (t or {}).get("ozet")
        rows.append(dict(satir(p, k, x), d=d, w=O.SAAT[x["er_when"]] if x.get("er_when") in ("A", "B") else None, kat=t["kat"] if z else None, y=f"{z['art']} / {z['n']}" if z else None,          # type: ignore[index]
                         v=z["ort"] if z else U.cell(None, "Şirketin kendi ekranı açılınca geçmiş bilanço günleri alınır ve hesap yapılır", "mute", t="aç, hesaplansın", cmd=f"{p.sym(k)} ERN")))
    ad = lambda t: p.sym(t[2]).partition(":")[2]
    bas = f"Önümüzdeki {pen} günde {tr.fmt(len(xs), 0)} şirket bilanço açıklayacak" + (f"; en büyükleri {ad(kes[0])}, {ad(kes[1])} ve {ad(kes[2])}." if len(kes) > 2 else ".")
    if T:
        en = max(T, key=lambda k: T[k]["ozet"]["ort"])
        bas += f" Geçmişine göre en çok oynayabilecek olan {en.partition(':')[2]}: bilanço günlerinde ortalama {tr.pct(T[en]['ozet']['ort'], 1)} hareket etti." + (f" Hesap {len(T)} şirkette var." if len(T) < len(xs) else "")
    cols = [U.col("code", "Kod", "sym"), U.col("kisa", "Ad"), U.col("d", "Gün", "date", al="l"), U.col("w", "Saat", nm=True), U.col("v", "Bilançoda ortalama hareketi", "pc", tip="Kendi geçmişi: son yirmi bilançonun ilk günündeki değişimin ortalama büyüklüğü. Opsiyon fiyatlarından çıkan bir beklenti değildir"),
            U.col("kat", "Olağan güne oranı", "x", tip="Bilanço gününün hareketi ÷ olağan gününün hareketi", nm=True), U.col("y", "Yükseldiği", al="r", tip="Yükseldiği bilanço günleri ÷ bütün bilanço günleri", nm=True), U.col("mcap", f"Piyasa değeri, {p.ccy}", "big", nm=True)]
    return [U.note(bas), U.table(f"Önümüzdeki {pen} günde açıklayacaklar, bilançoda en çok oynayan üstte", cols, rows, nosort=False, limit=12, search=len(rows) > 40, cmd="{sym} ERN", note="Hesap yalnız sayfası açılmış şirketlerde var; “aç, hesaplansın” yazan satıra tıklayınca yapılır ve buraya eklenir. Ötekiler piyasa değerine göre sıralıdır.")]


# --- KAP: olay defteri ------------------------------------------------------------------------------------------------------
SUZ = [("2", "Önemliler"), ("bilanco", "Bilanço"), ("yonetim", "Yönetim"), ("sozlesme", "Sözleşme"), ("sermaye", "Sermaye"), ("0", "Hepsi")]


def _yok(c) -> NoData:
    """ABD'ye bildirim vermeyen şirket: duvar yerine açılabilecek ekranlar"""
    b, yerine = borsa.of(c.r), " · ".join(f"`{c.sym} {k}`" for k in ("N", "ERN", "DVD"))
    if c.r["kind"] == "US" or not b:
        return NoData(f"{c.code} SEC'in şirket listesinde bulunamadı", yerine)
    return NoData(f"{c.code} ABD'de kayıtlı değil, SEC'e bildirim vermiyor", f"{b.country} şirketlerinin resmî bildirimlerini toplu veren açık bir kaynağımız yok. {yerine}")


def _sirket(c):
    if etf.is_fund(c.r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur, şirket gibi olay bildirmez", f"Fiyat ve getiriler: `{c.sym} DES`")
    s = edgar.sirket(c.sym, 9)
    if s is None:
        raise _yok(c)
    c.meta(s.meta)
    return s


def _sonu(k: str, o: O.Olay, os: Sequence[O.Olay], hepsi: Sequence[edgar.Bildirim]) -> str:
    """Bayrağın kapandığını söyleyen söz; sürüyorsa ya da kapanması diye bir şey yoksa boş"""
    if k == "gecikme":
        y = O.yetisen(o, hepsi)
        return f"rapor {tr.fmt(O._fark(y.gun, o.b.gun), 0)} gün sonra geldi" if y else ""
    y = min((x.b for x in os if O.KALKTI in x.adlar and x.b.ts > o.b.ts), key=lambda b: b.ts, default=None) if k == "borsa" else None
    return f"uyarı {tr.day(y.gun)} günü kalktı" if y else ""


def _bayrak_kutulari(fl: Dict[str, List[O.Olay]], os: Sequence[O.Olay], hepsi: Sequence[edgar.Bildirim], ilk: int) -> Tuple[dict, List[Tuple[str, O.Olay]]]:
    """Beş bayrağın kutusu ve son bir yılda çıkmış olanlar. ilk: liste beş yıl geri gitmiyorsa başladığı gün"""
    yeni, xs, sinir = [], [], cal.today() - O.YIL * 10000
    for k in fl:
        (ad, n), ys = O.BAYRAK[k], [o for o in fl[k] if o.b.gun >= sinir]
        if not ys:
            xs.append((ad, "yok", "str", f"{tr.day(ilk)} gününden beri" if ilk else f"son {O.YIL} yılda", "str", n))
            continue
        o, bitti, taze = ys[0], _sonu(k, ys[0], os, hepsi), ys[0].b.gun >= ago(years=1)
        if taze:
            yeni.append((k, o))
        alt = bitti or ("rapor daha gelmedi" if k == "gecikme" else f"{tr.day(ilk)} gününden beri {len(ys)} kez" if ilk else f"son {O.YIL} yılda {len(ys)} kez")
        xs.append((ad, o.b.gun, "date", U.cell(alt, c="" if bitti and not taze else "warn" if bitti or not taze else "bad"), "str", n))
    return U.tiles(xs), yeni


def _bayrak_sozu(k: str, o: O.Olay, os: Sequence[O.Olay], hepsi: Sequence[edgar.Bildirim]) -> str:
    g, bitti = tr.day(o.b.gun), _sonu(k, o, os, hepsi)
    if k == "gecikme":
        return f"{g} günü raporunu süresinde yetiştiremeyeceğini bildirdi; {bitti or 'rapor daha gelmedi'}."
    if k == "borsa" and O.BELIRSIZ in o.adlar:
        return f"{g} günü borsa kaydıyla ilgili bir bildirim verdi: uyarı da olabilir, başka borsaya geçiş de."
    if k == "borsa":
        return f"{g} günü borsadan çıkarma uyarısı aldığını bildirdi; {bitti}." if bitti else f"{g} günü borsadan çıkarma uyarısı aldığını bildirdi."
    return {"denetci": f"{g} günü bağımsız denetçisinin değiştiğini bildirdi.", "guven": f"{g} günü eski mali tablolarına güvenilmemesini istedi.", "iflas": f"{g} günü iflas başvurusu bildirdi."}[k]


def defter(c) -> list:
    """Olay defteri. Tepki, bildirimden önceki son kapanıştan bildirimi fiyatlayan ilk kapanışa kadar olan değişimdir. Kapanıştan sonra (New York 16.00) gelen bildirimin tepkisi ertesi gündedir."""
    c.title, c.sub = "Olay defteri", "SEC'e verilen resmî bildirimler"
    ara = " ".join(c.args)                              # "AAPL KAP bilanço" süzgeci açar, "AAPL KAP denetçi" adında geçenleri bulur
    suz = next((a for a, n in SUZ if len(ara) > 3 and any(tr.fold(x).startswith(tr.fold(ara)) for x in (n, dil.t(n)))), "") if ara else ""
    if ara:
        c.p.setdefault("w", suz or "0")
        c.p.setdefault("p", "1095" if suz else "0")
        ara = "" if suz else tr.fold(ara)
    s = hata = None
    try:
        s = _sirket(c)
    except FetchError as e:
        hata = e
    disli = bool(s and O.disli(s))
    w = c.opt("w", "Göster", SUZ, "0" if disli else "2", tip="Önemliler: türü önemli sayılanlar ve ardından fiyatın olağan gününün üç katından çok oynadıkları")
    p = int(c.opt("p", "Dönem", [("365", "1 yıl"), ("1095", "3 yıl"), ("1825", "5 yıl"), ("0", "Eldeki hepsi")], "1095"))
    if not s:
        return _bekle(hata, "Şirketin resmî bildirimleri")                                                                     # type: ignore[arg-type]
    b = borsa.of(c.r)
    hepsi, ilk = O.gecmis(s)
    os = O.olaylar(hepsi, O.borsa_okuma(s, hepsi))
    if not os:
        raise NoData(f"{c.code} için kayıtlı bildirim yok")
    bas, k = ago(days=p) if p else 0, _kiyas(c.r)
    try:
        f = O.fiyatlar(c.r, max(ago(years=O.YIL + 1), 0) if p else 0)
        incoming(c)
    except FetchError as e:
        c.warn(f"Fiyat geçmişi daha gelmedi; bildirimlerden sonraki hareket şimdilik boş. {e.message()}")
        f = ([], [], [])
    u = O.olagan(f)
    fl = O.bayraklar(os)
    rows, yil, gor = [], ago(years=1), []
    cev_ad = {n: tr.fold(f"{n} {dil.t(n)}") for n in {n for o in os for n in o.adlar}} if ara else {}             # söz seçili dildeki adda da aranır
    for o in os:
        if o.b.gun < bas:
            break
        q = O.olc(b, o.b.ts, f) if b and o.b.ts else {"r1": None, "x1": None, "d": 0}
        sert = bool(u and q["r1"] is not None and abs(q["r1"]) >= SERT * u)
        if w == "2" and o.onem < 2 and not sert or w not in ("2", "0") and w not in o.konu or ara and ara not in " ".join((*(cev_ad[n] for n in o.adlar), tr.fold(o.b.tur), o.b.madde)):
            continue
        gor.append((o, q))
        rows.append({"d": o.b.gun, "t": U.cell(_saat(o.b.ts), _senin(o.b.ts)) if o.b.ts else None, "ad": U.cell(" · ".join(o.adlar), url=edgar.adres(s.cik, o.b), c="bad" if o.bayrak else ""), "k": " · ".join(O.KONU[x] for x in o.konu[:2]),
                     "r": U.cell(q["r1"], "Aynı gün birden çok bildirim olabilir; hareket tek başına bundan gelmeyebilir" if sert else "") if q["r1"] is not None else None, "x": q["x1"], "f": o.b.tur + (f" {o.b.madde.replace(',9.01', '').replace(',', ', ')}" if o.b.tur.startswith("8-K") and o.b.madde else ""), "_s": "b" if o.onem > 2 or sert else ""})
    son = [o for o in os if o.b.gun >= yil]
    on = [o for o in son if o.onem > 1]
    kutu, yeni = _bayrak_kutulari({k: v for k, v in fl.items() if k == "gecikme" or not disli}, os, hepsi, ilk)
    cev = [f"Şirket son bir yılda {len(on)} önemli bildirim verdi."] if on else ["Şirket son bir yılda önemli sayılan bir bildirim vermedi."]
    if yeni:
        cev += [_bayrak_sozu(a, o, os, hepsi) for a, o in yeni[:3]]
    elif disli:
        cev += [f"{tr.day(ilk)} gününden beri raporunu geciktirdiğine dair bildirimi yok." if ilk else f"Son {O.YIL} yılda raporunu geciktirdiğine dair bildirimi yok.", "Yabancı şirket formunda (6-K) konu yazılmadığı için denetçi değişikliği ya da borsa uyarısı gibi bayraklar buradan görülemez."]
    elif any(fl.values()) and any(o.b.gun >= cal.today() - O.YIL * 10000 for v in fl.values() for o in v):
        cev.append("Son bir yılda kırmızı bayrak yok; daha eskileri aşağıda.")
    else:
        temiz = "raporunu geciktirmedi, denetçisini değiştirmedi, eski tablolarını geri çekmedi, borsadan çıkarma uyarısı almadı"
        cev.append(f"{tr.day(ilk)} gününden beri kırmızı bayrak yok: {temiz}." if ilk else f"Son {O.YIL} yılda kırmızı bayrak yok: {temiz}.")
    out: List[Any] = [U.note(" ".join(cev), "warn" if yeni else ""), dict(kutu, title="Kırmızı bayraklar")]
    if ilk:
        c.warn(f"{c.code} çok sayıda belge veriyor; elimizdeki liste {tr.day(ilk)} gününe kadar geri gidiyor." + (" Daha eskileri arkada alınıyor; gelince ekran yenilenir." if O.suruyor(s) else ""))
    if f[0] and gor:
        i = next((i for i, d in enumerate(f[0]) if d >= max(bas, gor[-1][0].b.gun)), 0)
        i = max(0, min(i, len(f[0]) - 60))
        d_, v_ = U.thin(f[0][i:], f[1][i:], 900)
        on_ = [(q["d"], o.adlar[0], "down" if o.bayrak else "") for o, q in gor if q["d"] and (o.onem > 1 or w not in ("2", "0"))][:60]
        out.append(U.line("Fiyat ve bildirimler", [U.series(c.code, d_, v_, kind="area", color=1)], f="px", h=190, log=True, marks=on_, dec=inst.decimals(c.r), note="Kesik dikey çizgiler listedeki bildirimlerin fiyatlandığı günlerdir; üzerine gelince ne olduğu yazar."))
    ad = dict(SUZ)[w]
    out.append(U.table(f"“{' '.join(c.args)[:40]}” geçen {tr.fmt(len(rows), 0)} bildirim" if ara else f"{tr.fmt(len(rows), 0)} bildirim", [U.col("d", "Gün", "date", al="l"), U.col("t", "New York saati", nm=True, tip="Kurumun bildirimi kabul ettiği an. Üzerine gelince kendi saatin"), U.col("ad", "Ne oldu", w="wide", tip="Tıklayınca SEC'teki asıl belge açılır"), U.col("k", "Konu", nm=True),
                                                             U.col("r", "Ertesi gün fiyat", "pct", tip="Bildirimden önceki son kapanıştan bildirimi fiyatlayan ilk kapanışa; seans içinde geldiyse aynı günün kapanışı"), U.col("x", "Endeks farkı", "pct", tip=f"{k} endeksine göre", nm=True), U.col("f", "Belge türü", nm=True)],
                       rows, limit=40, search=len(rows) > 40, empty="Bu sözün geçtiği bildirim yok; Göster ve Dönem süzgeçlerine de bak" if ara else "Bu süzgece uyan bildirim yok" if w != "2" else "Bu dönemde önemli sayılan bildirim yok; Göster'den Hepsi'ni seç",
                       note="Yöneticilerin ve büyük ortakların kendi alım satımları (Form 3, 4, 5, 144) bu deftere girmez." + (f" Kalın satırlar kırmızı bayraklar ve ardından fiyatın olağan gününün ({tr.pct(u, 1)}) üç katından çok oynadığı bildirimlerdir." if u else "")))
    if ad == "Önemliler" and not disli:
        out.append(U.note(f"Bu tür bildirimlerden sonra hisse genellikle ne yapıyor: `{c.sym} OLAY` · Bilançoların tepkisi: `{c.sym} ERN`"))
    return out


# --- OLAY: olay türlerinin sayımı -------------------------------------------------------------------------------------------
ENAZ = 10                       # bundan az örnekte ortanca yerine aralık yazılır
COK = "İlk günkü hareketin, hissenin olağan gününden büyük olduğu olaylar. Rastgele seçilmiş günlerde bu yarı yarıya olur"


def _pay(z: Optional[dict]) -> Optional[str]:
    return f"{z['art']} / {z['n']}" if z else None


def sayim(c) -> list:
    """Her bildirim türünden sonraki ilk gün ve yirmi gün, son beş yıl. Aynı bildirimde bilanço da varsa öteki maddeler sayılmaz: o günün hareketi bilançonundur."""
    c.title, c.sub = "Olaylardan sonra", "SEC'e verilen bildirimlerin türüne göre"
    try:
        s = _sirket(c)
        if O.disli(s):
            raise NoData(f"{c.code} ABD'ye yabancı şirket formuyla (6-K) bildirim veriyor; bu formda konu yazılmadığı için olaylar türüne ayrılamıyor", f"Bildirimlerin listesi: `{c.sym} KAP`")
        f = O.fiyatlar(c.r, ago(years=O.YIL + 1))
    except FetchError as e:
        return _bekle(e, "Şirketin resmî bildirimleri")
    incoming(c)
    u, k = O.olagan(f), _kiyas(c.r)
    hepsi, ilk = O.gecmis(s)
    var = O.say(c.r, hepsi, f)
    if not var or not u:
        raise NoData(f"{c.code} için sayılacak kadar bildirim ya da fiyat geçmişi yok", f"Bildirimlerin listesi: `{c.sym} KAP`")
    adlar = dict(O.SAYIM)
    soz = tr.fold(" ".join(c.args))                     # "AAPL OLAY yönetici"
    if soz:
        bul = next((a for a, n in O.SAYIM if a in var and (soz in tr.fold(f"{n} {dil.t(n)}") or soz == a)), None)
        if bul:
            c.p.setdefault("t", bul)
        else:
            c.warn(f"“{' '.join(c.args)[:40]}” bu şirketin bildirim türleri arasında yok. ABD hissesinde yalnız SEC'e bildirilen olaylar sayılır.")
    t = c.opt("t", "Olay", [(a, n) for a, n in O.SAYIM if a in var], "2.02" if "2.02" in var else next(a for a, _ in O.SAYIM if a in var), kind="select")
    try:
        H = O.havuz()
    except FetchError:
        H = {"n": 0, "t": {}}
        c.warn("Öteki şirketlerin sayımı arkada yapılıyor; bitince ekran kendiliğinden yenilenir.")
    rows = []
    for a, n in O.SAYIM:
        if a not in var:
            continue
        z, x, y = O.ozet(q["r1"] for q in var[a]), O.ozet(q["x1"] for q in var[a]), O.ozet(q["x20"] for q in var[a])
        assert z is not None
        h = [q[3] for q in H["t"].get(a) or []]
        cok = len(h) >= ENAZ
        rows.append({"n": U.cell(n, cmd=f"{c.sym} OLAY t={a}"), "k": z["n"], "o": f"{O.oynak((q['r1'] for q in var[a]), u)} / {z['n']}", "buy": z["buy"], "kat": z["buy"] / u, "p": _pay(z), "x": x["med"] if x else None, "y": y["med"] if y else None,
                     "hk": len(h) or None, "ho": 100 * O.oynak(h, 1) / len(h) if cok else None, "hkat": stats.median(h) if cok else None, "_s": "hl" if a == t else ""})
    xs = var[t]
    z, x = O.ozet(q["r1"] for q in xs), O.ozet(q["x1"] for q in xs)
    assert z is not None
    ad, m, og = adlar[t], O.oynak((q["r1"] for q in xs), u), tr.pct(u, 1)
    h = H["t"].get(t) or []
    bas = f"“{ad}” bildirimi {f'{tr.day(ilk)} gününden beri' if ilk else f'son {O.YIL} yılda'} {z['n']} kez geldi."
    if z["n"] < ENAZ:
        bas += f" İlk gün fiyat {tr.pct(z['lo'], 1, True)} ile {tr.pct(z['hi'], 1, True)} arasında değişti; bu kadar az örnekten kural çıkmaz." if z["n"] > 1 else f" İlk gün fiyat {tr.pct(z['lo'], 1, True)} değişti; tek örnekten kural çıkmaz."
    elif O.etkili(m, z["n"]):
        bas += f" Fiyat ilk gün {m} kez olağan gününden ({og}) çok oynadı; ortanca hareketi {tr.pct(z['buy'], 1)}."
    else:
        bas += f" Fiyat ilk gün {m} kez olağan gününden ({og}) çok oynadı. Rastgele günlerin de yarısı böyledir; bu bildirimin fiyatı oynattığı söylenemez."
    out: List[Any] = [U.note(bas)]
    q = xs[:40][::-1]
    gun = lambda e: tr.ymd(edgar.yerel(e["ts"]))
    g = U.bars(f"{ad}: ilk gün", [tr.day(gun(e)) for e in q], [{"name": "Değişim", "v": [e["r1"] for e in q], "color": 1}], f="pct", sign=True, h=220, labels=False, refs=[(u, "olağan günü")], tips=[[(f"{k} farkı", tr.pct(e["x1"], 1, True))] for e in q])
    kar = [{"n": c.code, "k": z["n"], "o": 100 * m / z["n"], "buy": z["buy"], "ort": z["ort"], "med": z["med"], "x": x["med"] if x else None, "p": _pay(z)}]
    if len(h) >= ENAZ and H["n"] > 1:
        a_, e_ = O.ozet(v[0] for v in h), O.ozet(v[1] for v in h)
        assert a_ is not None
        kar.append({"n": f"Eldeki {H['n']} şirket", "k": a_["n"], "o": 100 * O.oynak((v[3] for v in h), 1) / len(h), "buy": a_["buy"], "ort": a_["ort"], "med": a_["med"], "x": e_["med"] if e_ else None, "p": _pay(a_)})
    kt = U.table("Bu olaydan sonraki ilk gün", [U.col("n", ""), U.col("k", "Kez", "int"), U.col("o", "Olağandan çok oynadığı", "pc", tip=COK, dec=0), U.col("buy", "Ortanca hareket", "pc", tip="Yönüne bakmadan; olayların yarısında hareket bundan büyük"), U.col("ort", "Ortalama hareket", "pc", tip="Yönüne bakmadan; bir iki sert gün ortalamayı yükseltir", nm=True),
                                                U.col("med", "Ortanca değişim", "pct", tip="Yönüyle"), U.col("x", f"{k} farkı", "pct", tip="Yönüyle, ortanca", nm=True), U.col("p", "Yükselen", al="r")], kar, nosort=True, search=False, csv=False,
                 note="Eldeki şirketler: bildirim listesi ve fiyat geçmişi bu bilgisayarda bulunanlar. Baktığın şirketler olduğu için piyasanın bütününü temsil etmez." if len(kar) > 1 else "Başka ABD şirketlerinin ekranlarını açtıkça karşılaştırma satırı eklenir.")
    out.append(U.row(g, kt))
    out.append(U.table("Hangi bildirim fiyatı oynatıyor", [U.col("n", "Bildirim", w="wide"), U.col("k", "Kez", "int", top=c.code, nm=True), U.col("o", "Olağandan çok oynadığı", al="r", top=c.code, tip=COK), U.col("buy", "Ortanca hareket", "pc", top=c.code, tip="İlk gün, yönüne bakmadan"), U.col("kat", "Olağan güne oranı", "x", top=c.code, tip=f"Ortanca hareket ÷ olağan günü ({og}: son {O.YIL} yılın ortanca günlük değişimi)", nm=True),
                                                            U.col("p", "Yükselen", al="r", top=c.code, nm=True), U.col("x", f"{k} farkı, ilk gün", "pct", top=c.code, tip="Yönüyle, ortanca", nm=True), U.col("y", "20 günde", "pct", top=c.code, tip=f"{k} endeksine göre farkın ortancası", nm=True),
                                                            U.col("hk", "Kez", "int", top="Eldeki şirketler", nm=True), U.col("ho", "Olağandan çok oynadığı", "pc", top="Eldeki şirketler", tip=f"Her şirket kendi olağan gününe göre; en az {ENAZ} örnekte", dec=0, nm=True), U.col("hkat", "Olağan güne oranı", "x", top="Eldeki şirketler", tip="Ortanca", nm=True)],
                       rows, nosort=True, search=False, note=f"Rastgele günlerde de yarı yarıya olağandan çok oynar: sayı yarıyı belirgin aşmıyorsa o bildirim fiyatı oynatmıyor demektir. {ENAZ} kezden az görülende sonuç çıkmaz. Bir bildirimde birden çok konu varsa o gün her birinde sayılır; bilanço gününe düşenler yalnız bilançoda sayılır."))
    out.append(U.table(f"{ad}: günleri", [U.col("d", "Gün", "date", al="l"), U.col("t", "New York saati", nm=True), U.col("r1", "İlk gün", "pct"), U.col("x1", "Endeks farkı", "pct"), U.col("x5", "5. gün farkı", "pct", nm=True), U.col("x20", "20. gün farkı", "pct"), U.col("b", "Belge", csv=False)],
                       [{"d": gun(e), "t": U.cell(_saat(e["ts"]), _senin(e["ts"])), "r1": e["r1"], "x1": e["x1"], "x5": e["x5"], "x20": e["x20"], "b": U.cell("aç", url=edgar.ozet_adres(s.cik, e["no"]))} for e in xs], nosort=True, search=False, limit=12))
    return out
