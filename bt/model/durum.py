"""Durum: her veri kaynağının, her borsanın ve programın kendisinin ışığı.

Renk kararı yalnız buradadır: `isik` (satır), `borsa_isik` (dünya borsası), `kesik` (internet) ve `hukum` (bütünü) girdisinden başka bir şeye bakmaz.
Altındaki ölçüler depodan “eldeki veri ne kadar taze” sorusunu yanıtlar. DURUM ekranı, üst çubuktaki ışık ve testler hep `bak` ile bu işlevlere gelir.

yesil    son alım başarılı ve veri beklenen güncellikte
sari     gecikti ama eldeki veri kullanılabilir; ya da asıl kaynak çalışmıyor, yerine geçen devrede
kirmizi  üst üste başarısız ve veri belirgin eski; ya da programın kendisi bozuk
gri      karar verilemez: hiç denenmedi, program yeni açıldı, internet yok, veri toplama kapalı ya da kullanıcı o kaynağı kapattı
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from .. import VERSION
from ..core import cache, cal, db, errors, health, kaynak, paths, saat as S, tr
from ..core.db import mdb, udb
from ..core.http import breaker, saat_farki
from ..core.jobs import PULSE, SLEPT, scheduler
from ..core.log import log
from . import borsa, inst, series, ulke, yurtdisi

YESIL, SARI, KIRMIZI, GRI = "yesil", "sari", "kirmizi", "gri"
SIRA = {KIRMIZI: 0, SARI: 1, GRI: 2, YESIL: 3}                    # kötüden iyiye
SOZ = {YESIL: "çalışıyor", SARI: "gecikti", KIRMIZI: "çalışmıyor", GRI: "bekliyor"}
DK, SA, GUN = 60.0, 3600.0, 86400.0
YENI, UZUN = 10 * DK, 45 * DK                                     # açılıştan sonra ilk alım için tanınan süre; iş sıradaysa ya da sürüyorsa uzunu
CANLI = 5 * DK                                                    # bundan sık alınan veri canlıdır
ESKI = 3 * SA                                                     # bundan eski tek bir başarısızlık alarm sayılmaz
BAGLANMA = 3 * DK                                                 # açılıştan ya da uyanıştan sonra kablosuz ağın bağlanması için tanınan süre
SABAH = 15 * SA                                                   # borsanın akşam dosyaları kimi gün gece yarısından sonra çıkar; ertesi sabah 09:35'e dek beklenir
ACILDI = {"acilis": "Program yeni açıldı", "uyanis": "Bilgisayar yeni uyandı", "baglanti": "Bağlantı yeni geldi"}


DURGUN = ("kapali", "cevrimdisi", "secim")                        # veri toplanmayan kipler


class Ortam(NamedTuple):
    """Işıkların hesaplandığı koşullar."""
    t: float                       # hesap anı; veri toplanmıyorsa toplamanın sürdüğü son an
    simdi: float = 0.0             # gerçek an
    mod: str = "acik"              # acik | baska (öteki pencere topluyor) | kapali | cevrimdisi | secim (kaynaklar daha seçilmedi)
    bas: float = 0.0               # son açılış, uyanış ya da bağlantının geri gelişi
    kesik: float = 0.0             # 0 bağlantı var; yoksa son yanıtın anı
    olay: str = "acilis"           # bas hangisi: acilis | uyanis | baglanti

    @property
    def su(self) -> float:
        """Sözlerdeki “dün”, “14:05” gerçek ana göredir."""
        return self.simdi or self.t

    @property
    def baglaniyor(self) -> bool:
        """Bağlantı yok ama daha kurulmamış olabilir: bilgisayar uyanınca kablosuz ağın gelmesi bir iki dakika sürer."""
        return bool(self.kesik) and self.t - self.bas < BAGLANMA


# --- söz -----------------------------------------------------------------------------------------------------------------
def an(t: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(t, cal.TZ)


def sure(s: float) -> str:
    """150 → 3 dk; 7000 → 2 saat"""
    if abs(s - SA) < 60 or abs(s - GUN) < SA / 2:
        return "1 saat" if s < GUN / 2 else "1 gün"
    return "1 dk" if s < 90 else f"{round(s / DK)} dk" if s < 90 * DK else f"{round(s / SA)} saat" if s < 48 * SA else f"{round(s / GUN)} gün"


def saat(t: Optional[float], simdi: float) -> str:
    """14:05 · dün 18:35 · 25 Ara 18:35"""
    if not t:
        return "hiç"
    a, b = S.yerel(min(t, simdi)), S.yerel(simdi)
    return ("" if a.date() == b.date() else "dün " if (b.date() - a.date()).days == 1 else tr.day(tr.ymd(a), a.year != b.year) + " ") + a.strftime("%H:%M")


def gunu(d: int) -> str:
    return tr.day(d, d // 10000 != cal.today() // 10000)


# --- kural ---------------------------------------------------------------------------------------------------------------
SORUN = {errors.RATE: "istek sınırı koydu", errors.BLOCKED: "erişimi reddetti", errors.TRANSIENT: "yanıt vermiyor", errors.CONTRACT: "beklenmeyen bir yanıt gönderiyor, biçimi değişmiş olabilir",
         errors.EMPTY: "boş yanıt veriyor", errors.AUTH: "erişim anahtarı istiyor"}
RET = (errors.RATE, errors.BLOCKED, errors.AUTH)                  # kaynağın açık reddi: tek seferi de aksama sayılır


def _i(renk: str, neden: str = "", etki: str = "", yap: str = "") -> dict:
    return {"renk": renk, "neden": neden, "etki": etki, "yap": yap}


def _u(neden: str, etki: str = "", yap: str = "") -> dict:
    """Gecikme olmayan sarı: kendiliğinden geçmeyebilir, bakmak gerekir. Hükümde “gecikme” değil “uyarı” diye anılır."""
    return dict(_i(SARI, neden, etki, yap), uyari=True)


def kapali(ad: str, yedek: str = "", yok: bool = False) -> dict:
    """Gidilmeyen kaynak: ayarlardan kapalı ya da bağlantısı bu pakette yok. Arıza değil; hükümde bekleyenlerden ayrı sayılır."""
    if yok:
        return dict(_i(GRI, f"{ad} bu sürümde yok; yerine {yedek} kullanılıyor" if yedek else f"{ad} bu sürümde yok", yap="Sitenin koşulu programla okumaya izin vermiyor. Ayrıntısı için komut satırına “AYAR veri kaynakları” yaz."), kapali=True)
    return dict(_i(GRI, f"{ad} ayarlardan kapalı; " + (f"yerine {yedek} kullanılıyor" if yedek else "veri en son alındığı hâliyle durur"), yap="Açmak için komut satırına “AYAR veri kaynakları” yaz."), kapali=True)


def ariza(k: Optional[dict]) -> int:
    """Kaynak: 0 sağlam, 1 tek seferlik aksama, 2 üst üste başarısız ya da açık ret. Bağlantı yokken olan başarısızlık sayılmaz."""
    if not k or not k.get("last_err") or (k.get("last_ok") or 0) >= k["last_err"] or k.get("kind") == errors.NET or not k.get("fails"):
        return 0
    return 2 if k["fails"] >= 2 or k.get("kind") in RET else 1


def gecikme(t: float, son: Optional[float], sari: float, kirmizi: float) -> int:
    """Son başarılı alımın yaşına göre: 0 taze, 1 gecikti, 2 belirgin eski. Saat ileriyken yazılmış kayıt taze sayılır; yaşı bilinemez."""
    if not son:
        return 2
    x = t - son
    return 0 if x <= sari else 1 if x <= kirmizi else 2


def _nefes(js: Sequence[dict], o: Ortam) -> bool:
    """Açılıştan, uyanıştan ya da bağlantının dönüşünden sonra işin sırası daha gelmedi mi? Uyku yüzünden yarıda kopan ve ortak sırada bekleyen iş de daha çalışmamış sayılır."""
    if not o.bas:
        return False
    g = max(0.0, o.t - o.bas)
    bek = [j for j in js if (j.get("last_end") or 0) < o.bas or j.get("status") == "hata" and (j.get("last_start") or 0) < o.bas
           or j.get("running") and (j.get("last_ok") or 0) < o.bas and g < YENI or j.get("sirada") and g < ESKI]
    return bool(bek) and (g < YENI or any((j.get("running") or j.get("sirada")) and (g < UZUN or j.get("heavy")) for j in bek))


def _sonra(js: Sequence[dict], o: Ortam, bekle: float = 0) -> str:
    """Kullanıcının yapacağı: çoğu zaman hiçbir şey. bekle: devre kesicinin kalan süresi."""
    if o.mod == "secim":
        return "Veri kaynaklarını seçince kendiliğinden alınır."
    if o.mod == "cevrimdisi" or o.mod == "kapali" and js:
        return "Bu pencere veri toplamıyor; program olağan biçimde açılınca kendiliğinden alınır."
    if any(j.get("running") for j in js):
        return "Bir şey yapman gerekmiyor; şu an yeniden deneniyor."
    x = max(min((j["next_run"] for j in js if j.get("next_run")), default=0) - o.t, bekle or 0)
    if not js:
        return "Biraz sonra “şimdi dene”ye bas ya da ilgili ekranı yeniden aç." if x < DK else f"{sure(x)} sonra yeniden denenebilir."
    return f"Bir şey yapman gerekmiyor; {sure(x)} sonra yeniden denenecek." if x > 0 else "Bir şey yapman gerekmiyor; birazdan yeniden denenecek."


def isik(s: dict, o: Ortam) -> dict:
    """Bir satırın ışığı: {renk, neden, etki, yap}.

    Renge verinin tazeliği karar verir. Kaynağın birkaç denemede yanıt vermemesi taze veriyi eskitmez, iş kendiliğinden yeniden dener: ışık yeşil kalır, ayrıntıda not düşer.

    s: {"kaynak": sağlık kaydı ya da None, "ad": kaynağın adı, "is": iş kayıtları, "veri": ölçü, "etki": gecikince ne olur, "istek": yalnız ekran açılınca alınır, "bekle": devre kesicinin kalan süresi}
    ölçü: {"gec": 0 taze | 1 gecikti | 2 belirgin eski, "var": elde veri var mı, "neden": gecikmenin anlatımı, "yedek": devredeki ikinci kaynak, "is": geciken işler, "bilgi": tazeyken düşülecek not}"""
    v, k, js = s["veri"], s.get("kaynak"), s["is"]
    gec, var, hata = v.get("gec") or 0, v.get("var", True), ariza(k)
    if hata == 2 and k["fails"] == 1 and not any((j.get("sik") or j.get("every") or GUN) <= CANLI for j in js):
        hata = 1                                                  # günde birkaç kez sorulan kaynağın tek reddi, art arda başarısızlık değildir
    if o.kesik:
        return _i(GRI, "İnternet bağlantısı bekleniyor", yap="Bağlantı gelince kendiliğinden yenilenecek.")
    if not var and not (any(j.get("last_end") for j in js) if js else k and k.get("last_try")):
        if s.get("istek"):
            return _i(GRI, "Henüz gerekmedi; ilgili ekran açılınca alınır")
        return _i(GRI, "Şu an ilk kez alınıyor" if any(j.get("running") for j in js) else "Henüz denenmedi; sırası gelince alınacak")
    kaynak = ""
    if hata:
        kaynak = f"{s['ad']} {SORUN.get(k['kind'], 'yanıt vermiyor')}" + (f"; son {k['fails']} deneme başarısız" if k["fails"] > 1 else "") + (f", son başarılı alım {saat(k['last_ok'], o.su)}" if k.get("last_ok") else "")
    bekle = s.get("bekle") or 0
    dedi = f"Son {'denemede' if k['fails'] < 2 else str(k['fails']) + ' denemede'} {s['ad']} {SORUN.get(k['kind'], 'yanıt vermedi')}; veri yine de güncel" if hata else ""
    if s.get("istek"):                                            # beklenen bir takvimi yok ve kendiliğinden yeniden denenmez: yakın bir başarısızlık ışığı belirler, eskisi artık bir şey söylemez
        if not hata:
            return _i(YESIL)
        if var and k["fails"] < 3 and o.t - (k.get("last_ok") or 0) < GUN:
            return _i(YESIL, dedi + ", ekran açılınca yeniden denenir")
        if o.t - k["last_err"] > ESKI:
            return _i(GRI, f"Son deneme başarısızdı ({saat(k['last_err'], o.su)}: {SORUN.get(k['kind'], 'yanıt vermedi')}); ilgili ekran açılınca yeniden denenir")
        return _i(SARI if var or hata < 2 else KIRMIZI, kaynak, s["etki"], _sonra(js, o, bekle))
    if not gec:
        surekli = any(j.get("status") == "hata" and max((j.get("last_ok") or 0) + (j.get("every") or GUN), o.bas) + GUN < o.t for j in js)          # bir gündür sırası geldiği halde alınamıyor
        if hata == 2 and (surekli or v.get("yedek") and o.t - k["last_err"] < ESKI):
            return _i(SARI, kaynak + (f". Yerine {v['yedek']} kullanılıyor" if v.get("yedek") else ""), "Eldeki veri şimdilik güncel." if not v.get("yedek") else "", _sonra(js, o, bekle))
        return _i(YESIL, dedi + ", yeniden denenecek" if hata else v.get("bilgi") or "")
    gecen = v.get("is") or js
    if _nefes(gecen, o):
        return _i(GRI, "Şu an alınıyor" if any(j.get("running") for j in gecen) else "Tazeleniyor, sırasını bekliyor", yap="Bir şey yapman gerekmiyor.")
    if k and k.get("kind") == errors.NET and max(k.get("last_ok") or 0, o.bas) < (k.get("last_err") or 0) <= o.t < k["last_err"] + BAGLANMA:
        return _i(GRI, "İnternet bağlantısı bekleniyor", yap="Bağlantı gelince kendiliğinden yenilenecek.")          # kesintiyi ilk gören kaynak; ikincisi de düşünce tek kırmızı yanar
    x = next((j for j in gecen if j.get("status") == "hata" or j.get("fails")), None)          # yeniden denenirken durumu “çalışıyor”dur, ışık o arada değişmez
    if not var and not hata and not x:
        return _i(GRI, "Şu an ilk kez alınıyor" if any(j.get("running") for j in js) else "Henüz veri gelmedi")
    neden = kaynak or v.get("neden") or ""
    if not hata and x and x.get("msg"):
        neden = (v.get("neden") or "Veri gecikti") + f" ({x['msg'].rstrip('.')})"
    elif hata and v.get("neden") and not v.get("yas"):              # yaş ölçüsünün sözü kaynağınkiyle aynıdır
        neden += ". " + v["neden"]
    if v.get("yedek"):
        return _i(SARI, neden + f". Yerine {v['yedek']} kullanılıyor", s["etki"], _sonra(gecen, o, bekle))
    if gec == 1 or max(hata, min(2, (x.get("fails") or 0)) if x else 0) == 1:       # belirgin eski ama yalnız bir kez denenebildi: açılışın ilk denemesi boşa çıkmıştır
        return _i(SARI, neden, s["etki"], _sonra(gecen, o, bekle))
    son = (k or {}).get("last_ok") or max((j.get("last_ok") or 0 for j in js), default=0)
    return _i(KIRMIZI, neden, s["etki"], _sonra(gecen, o, bekle) + (" Günlerdir sürüyorsa kaynağın adresi ya da biçimi değişmiş olabilir; o zaman programın güncellenmesi gerekir." if son and o.t - son > 2 * GUN else ""))


def _is_gunu(b, a: int, z: int) -> int:
    """a'dan sonra, z dahil, borsanın açık olması beklenen gün sayısı."""
    d, e, n = tr.to_date(a), tr.to_date(z), 0
    while d < e and n < 400:
        d += dt.timedelta(days=1)
        n += d.weekday() in b.days
    return n


def _yarim(x: dict) -> bool:
    """Son kapanışın alımı yarım mı? Tamamlanınca fiyatı bilinen hisselerin hemen hepsi yeniden sorulmuş olur; kaynağın bıraktığı birkaç kod sayılmaz."""
    return not x["taze"] or x["q"] - x["taze"] > max(3, 0.3 * x["q"])


def borsa_isik(x: dict, o: Ortam) -> dict:
    """Bir dünya borsasının ışığı. Yabancı tatiller listelenmez: kapanıştan sonra sorulduğu halde hisseler de ana endeks de eski gündeyse o gün işlem yapılmamıştır.

    x: {"b": borsa, "n": etkin hisse, "q": fiyatı olan, "taze": kapanıştan sonra alınan, "gun": hisselerin en az beşte birinin ulaştığı gün, "bek": kapanmış olması gereken son iş günü, "idx": ana endeksin bek'e dek işlem gördüğü son gün,
    "is": alım işi, "bitti": son kapanışın alımı tamamlandı, "onemli": ABD ya da izlenen borsa, "kisik": iki kaynağından biri ayarlardan kapalı}"""
    if not x["n"]:
        return _i(GRI, "Şirket listesi henüz inmedi", yap="Bir şey yapman gerekmiyor; liste ilk kurulumda kendiliğinden iner.")
    if o.kesik:
        return _i(GRI, "İnternet bağlantısı bekleniyor", yap="Bağlantı gelince kendiliğinden yenilenecek.")
    js, etki = [x["is"]] if x.get("is") else [], f"{x['b'].country} hisseleri eski fiyatla görünür."
    sonraki = _sonra(js, o) if o.mod in DURGUN else "Bir şey yapman gerekmiyor; borsanın bir sonraki kapanışından sonra yeniden alınacak."
    if not x["q"]:
        return _i(GRI, "Fiyatlar henüz alınmadı", yap="Bir şey yapman gerekmiyor; borsalar sırayla alınıyor.")
    gun, bek = x["gun"], x["bek"]
    if gun >= bek and (x.get("kisik") or not _yarim(x)):
        return _i(YESIL)
    n = _is_gunu(x["b"], gun, bek)
    if gun < bek and x["taze"] >= x["q"] / 2:
        if gun < (x.get("idx") or 0) <= bek:
            return _i(SARI, f"Ana endeks {gunu(x['idx'])} gününde ama hisselerin çoğunun fiyatı {gunu(gun)} gününde; kaynak hisseleri henüz yenilememiş", etki, sonraki)
        if n <= 8:
            return _i(YESIL, f"{gunu(gun)} sonrasında işlem görünmüyor; büyük olasılıkla tatil")
        return _i(KIRMIZI if n > 15 and x["onemli"] else SARI, f"Kaynak {n} iş günüdür yeni fiyat vermiyor", etki, sonraki)
    if x.get("bitti"):                                            # tamamlanmış alım bir sonraki kapanışa dek yinelenmez
        return _i(KIRMIZI if n >= 3 and x["onemli"] else SARI, f"Kaynaklar {tr.fmt(x['q'] - x['taze'], 0)} hissenin {gunu(bek)} kapanışını vermedi", "O hisseler eski fiyatla görünür.", sonraki)
    if _nefes(js, o):
        return _i(GRI, "Sırada; borsalar tek tek alınıyor", yap="Bir şey yapman gerekmiyor.")
    if gun >= bek:                                                # gün, hisselerin beşte biriyle ilerler; kalanı eskiyse kutu yeşil görünmez
        if not x["taze"]:
            return _i(SARI, f"{gunu(bek)} kapanışı henüz alınmadı; eldeki fiyatlar seans içinden", etki, _sonra(js, o))
        return _i(SARI, f"{tr.fmt(x['q'] - x['taze'], 0)} hissenin {gunu(bek)} kapanışı henüz alınmadı; ötekiler güncel", "O hisseler eski fiyatla görünür.", _sonra(js, o))
    return _i(KIRMIZI if n >= 3 and x["onemli"] else SARI, f"{gunu(bek)} kapanışı henüz alınmadı; eldeki fiyatlar {gunu(gun)} gününden", etki, _sonra(js, o))


def kesik(saglik: Iterable[dict], t: float, bas: float = 0.0) -> float:
    """İnternet varsa 0, yoksa son yanıtın anı (hiç yanıt alınmadıysa 1). Son başarılı yanıttan beri en az iki ayrı kaynak “ağ yok” diye ya da en az dört ayrı kaynak
    yanıtsızlıktan başarısızsa bağlantı yoktur. Saat ileriyken yazılmış kayda bakılmaz."""
    rs = list(saglik)
    iyi = max((r["last_ok"] for r in rs if r.get("last_ok") and r["last_ok"] <= t + 120), default=0)
    kotu = [r["kind"] for r in rs if max(iyi, bas) < (r.get("last_err") or 0) <= t + 120 and r.get("kind") in (errors.NET, errors.TRANSIENT)]
    return (iyi or 1.0) if kotu.count(errors.NET) >= 2 or len(kotu) >= 4 else 0.0


def hukum(satirlar: Sequence[dict], borsalar: Sequence[dict], o: Ortam) -> dict:
    """Sayfanın tek cümlesi ve üst çubuktaki ışık: {renk, baslik, alt, say, n}. satirlar: {ad, renk, neden, yap, kapali, uyari, …}; borsalar: {ad, renk, kapali}. Geciken borsalar tek konu sayılır."""
    hepsi = list(satirlar) + list(borsalar)
    say: Dict[str, int] = {r: sum(x["renk"] == r and not x.get("kapali") for x in hepsi) for r in SIRA}
    say["kapali"], say["uyari"], n = sum(bool(x.get("kapali")) for x in hepsi), sum(bool(x.get("uyari")) for x in hepsi), len(hepsi)
    say[SARI] -= say["uyari"]

    def konu(renk: str) -> List[str]:
        q = [x["ad"] for x in satirlar if x["renk"] == renk]
        b = [x["ad"] for x in borsalar if x["renk"] == renk]
        return q + ([f"dünya borsaları ({', '.join(b) if len(b) < 4 else f'{len(b)} ülke'})"] if b else [])

    def liste(q: List[str]) -> str:
        return ", ".join(q[:3]) + (f" ve {len(q) - 3} konu daha" if len(q) > 3 else "")
    out = lambda renk, baslik, alt: {"renk": renk, "baslik": baslik, "alt": alt, "say": say, "n": n}
    durgun = o.mod in DURGUN
    if o.mod == "secim":
        return out(GRI, "Veri kaynakları seçilmedi", "Verilerin nereden geleceğini seçene kadar hiçbir siteye istek gitmez. Seçim ana ekranın başında: komut satırına TOP yaz.")

    def an_ekle(alt: str) -> str:
        """Veri toplanmıyorsa ışıkların hangi ana göre olduğu da yazılır; toplanmadığını alttaki kart söylüyorsa o yinelenmez."""
        kart = any("Bu pencere veri toplamıyor" in (q.get("yap") or "") for q in hepsi if q["renk"] in (KIRMIZI, SARI))
        return alt if not durgun else f"{alt} Işıklar son toplama anına ({saat(o.t, o.su)}) göre." if kart else f"{alt} Bu pencere veri toplamıyor; ışıklar son toplama anına ({saat(o.t, o.su)}) göre."
    kir, sar = konu(KIRMIZI), konu(SARI)
    kac = f"{len(sar)} uyarı var" if say["uyari"] == len(sar) else f"{len(sar)} konuda gecikme {'ya da uyarı ' if say['uyari'] else ''}var"
    if o.baglaniyor and not kir:
        return out(GRI, "İnternet bağlantısı bekleniyor", f"{ACILDI[o.olay]}. Bağlantı gelince her şey kendiliğinden yenilenir; ekranlar o zamana dek eldeki veriyle çalışır.")
    if o.kesik and not o.baglaniyor:
        diger = [x for x in kir if x != "İnternet bağlantısı"]
        return out(KIRMIZI, "İnternet bağlantısı yok", (f"Son yanıt {saat(o.kesik, o.su)}. " if o.kesik > 1 else "") + "Ekranlar eldeki veriyle çalışır; bağlantı gelince hepsi kendiliğinden yenilenir. Kablosuz ağını ya da kabloyu denetle." + (f" Ayrıca çalışmıyor: {liste(diger)}." if diger else ""))
    asagi = "Ayrıntısı ve ne yapılacağı aşağıda."          # neden, etki ve yapılacak iş konunun kartında
    if kir:
        return out(KIRMIZI, f"{len(kir)} şey çalışmıyor: {liste(kir)}", an_ekle(asagi + (f" Ayrıca {kac}." if sar else "")))
    if durgun and (not o.t or o.simdi - o.t > GUN):
        return out(GRI, "Veri toplama kapalı", ("Eldeki veri " + saat(o.t, o.su) + " tarihinden." if o.t else "Bu klasörde henüz veri toplanmamış.") + " Programı olağan biçimde açınca kendiliğinden yenilenir.")
    if sar:
        return out(SARI, f"Çalışıyor, {kac}: {liste(sar)}", an_ekle(asagi))
    bek = say[GRI]
    if bek * 4 >= n - say["kapali"]:                              # dörtte biri bilinmiyorken “her şey yolunda” denmez
        if durgun:
            return out(GRI, "Veri toplama kapalı", f"{say[YESIL]} denetim yeşil, {bek} tanesinin verisi eksik ya da denetlenmiyor. Programı olağan biçimde açınca kendiliğinden tamamlanır.")
        yeni = o.t - o.bas < (UZUN if o.olay == "acilis" else ESKI)
        return out(GRI, f"{ACILDI[o.olay]}, veriler tazeleniyor" if yeni else "İlk veriler toplanıyor",
                   f"{say[YESIL]} denetim yeşil, {bek} tanesi sırasını bekliyor. {'Çoğu birkaç dakikada tamamlanır, dünya borsaları tek tek alındığı için daha uzun sürer' if yeni else 'İlk kurulumda birkaç saat sürebilir'}; bu sırada ekranları kullanabilirsin.")
    kalan = (f", {bek} tanesi {'bu kipte denetlenmiyor' if durgun else 'sırasını bekliyor'}" if bek else "") + (f", {say['kapali']} tanesi kapalı duran kaynaklardan" if say["kapali"] else "")
    return out(YESIL, "Her şey yolunda", an_ekle((f"{n} denetimin {say[YESIL]} tanesi yeşil{kalan}." if kalan else f"{n} denetimin hepsi yeşil.") + " Yapman gereken bir şey yok."))


# --- ölçüler: eldeki veri ne kadar taze ------------------------------------------------------------------------------------
class Depo:
    """Bir hesabın okudukları; aynı sorgu iki kez çalışmaz."""

    def __init__(self):
        self.saglik = {r["src"]: r for r in mdb.rows("SELECT * FROM health")}
        self.isler = {}
        for j in scheduler.status():
            q = scheduler.jobs[j["name"]]
            self.isler[j["name"]] = dict(j, every=q.every or q.open_every or GUN, sik=q.open_every, retry=q.retry, heavy=q.heavy, sirada=j["msg"].endswith("sırada"))          # jobs/borsalar.lane
        self.kesici = {x["host"]: x["left"] for x in breaker.open_hosts()}
        self.kapali = {k for k in health.SOURCES if health.closed(k)}
        self._m: Dict[tuple, Any] = {}

    def i(self, ad: str) -> dict:
        return self.isler.get(ad) or {"name": ad, "title": ad, "running": False, "status": "bekliyor", "msg": "", "last_ok": None, "last_end": None, "last_start": None, "next_run": None, "fails": 0, "every": GUN, "sik": 300, "retry": 600, "heavy": False}

    def val(self, sql: str, *a):
        if (sql, a) not in self._m:
            self._m[sql, a] = mdb.val(sql, *a)
        return self._m[sql, a]

    def kv(self, k: str) -> float:
        return self.val("SELECT fetched FROM kv WHERE k=?", k) or 0.0

    def son(self, *ad: str) -> float:
        """İşlerin en eski son başarısı."""
        return min(self.i(a)["last_ok"] or 0.0 for a in ad)

    def bekle(self, src: Sequence[str]) -> float:
        return max((self.kesici.get(h, 0.0) for s in src for h in health.HOSTS.get(s, ())), default=0.0)


def _yas(o: Ortam, son: float, sari: float, kirmizi: float, metin: str = "", ne: str = "Son başarılı alım", **k) -> dict:
    g = gecikme(o.t, son, sari, kirmizi)
    return dict({"gec": g, "var": bool(son), "metin": metin, "yas": True, "neden": f"{ne} {saat(son, o.su)}" if g and son else "", "kural": f"{sure(sari)} içinde yenilenmezse sarı, {sure(kirmizi)} geçerse kırmızı olur"}, **k)


def _gunluk(o: Ortam, gun: Optional[int], pay: float, kac: int = 0, ad: str = "veri", **k) -> dict:
    """Her işlem günü yayımlanan veri. pay: bültenin beklendiği andan sonra tanınan süre; kac: kaynağın olağan gecikmesi, işlem günü."""
    bek = cal.last_expected_eod(an(o.t - pay))
    for _ in range(kac):
        bek = cal.prev_trading_day(bek)
    son = cal.last_expected_eod(an(o.t))
    for _ in range(kac):
        son = cal.prev_trading_day(son)
    kural = f"Bir işlem günü eksikse sarı, üç gün eksikse kırmızı olur; bülten saati {S.bugun(18 + 35 / 60)}, sonrasında {sure(pay)} beklenir" + (f", kaynak {kac} iş günü geriden gelir" if kac else "")
    if not gun:
        return dict({"gec": 2, "var": False, "metin": "", "neden": "", "kural": kural}, **k)
    n = max(1, len(cal.trading_days(gun, bek)) - 1) if gun < bek else 0
    return dict({"gec": 0 if not n else 1 if n < 3 else 2, "var": True, "gun": gun, "metin": gunu(gun), "neden": (f"{gunu(bek)} tarihli {ad} henüz gelmedi" if n == 1 else f"Son {n} işlem gününün verisi eksik") if n else "",
                 "bilgi": f"{gunu(son)} tarihli {ad} bekleniyor; akşam ile ertesi sabah arasında yayımlanır" if not n and gun < son else "", "kural": kural}, **k)


def _isler_yas(b: Depo, o: Ortam, ad: Sequence[str], metin: str = "", en_az: float = 0) -> dict:
    """Takvimi işin kendi sıklığı olan veriler: süresini en çok aşan iş belirler. en_az: aylarca değişmeyen veride işin bir iki turu kaçırması gecikme değildir."""
    kotu: List[Tuple[int, dict]] = []
    for a in ad:
        j = b.i(a)
        if j["last_end"]:
            sari = max(en_az, 1.5 * j["every"] + j["retry"] + 1800)
            g = gecikme(o.t, j["last_ok"], sari, sari + 3 * GUN)
            if g:
                kotu.append((g, j))
    kural = (f"{sure(en_az)} içinde" if en_az else "Kendi sıklığının bir buçuk katı içinde") + " yenilenmezse sarı, üç gün daha geçerse kırmızı olur"
    var = any(b.i(a)["last_ok"] for a in ad)
    if not kotu:
        return {"gec": 0 if var else 2, "var": var, "metin": metin, "neden": "", "kural": kural}
    return {"gec": max(g for g, _ in kotu), "var": var, "metin": metin, "neden": "; ".join(f"“{j['title']}” en son {saat(j['last_ok'], o.su)} tamamlandı" if j["last_ok"] else f"“{j['title']}” hiç tamamlanamadı" for _, j in kotu[:3]), "kural": kural, "is": [j for _, j in kotu]}


def _birlikte(a: dict, *q: dict) -> dict:
    """İlk ölçünün anlatımıyla en kötüsünün gecikmesi."""
    x = max((a,) + q, key=lambda v: v["gec"] if v.get("var", True) else -1)
    return dict(a, gec=x["gec"], neden=x["neden"], **({"is": x["is"]} if x.get("is") else {})) if x is not a and a.get("var", True) else a


def _zaman(s: Optional[str]) -> float:
    """Depodaki “2026-12-25 17:50” (İstanbul saati) → unix"""
    try:
        return dt.datetime.strptime((s or "")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=cal.TZ).timestamp()
    except ValueError:
        return 0.0


def _bulten_gunu(b: Depo) -> int:
    return b.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'") or 0


def _kotasyon(b: Depo, o: Ortam) -> dict:
    n, j, ts = an(o.t), b.i("kotasyon"), _zaman((b.saglik.get("isy.quote") or {}).get("as_of"))
    q = 3 * j["sik"] + 180
    kural = f"Seans açıkken {sure(q)} içinde yeni fiyat gelmezse sarı, bir saat gelmezse kırmızı olur. Piyasa kapalıyken son kapanış yeterlidir"
    g = tr.ymd(an(ts)) if ts else 0
    if cal.is_open(n):
        a = dt.datetime.combine(n.date(), cal.session(n.date())[0], cal.TZ).timestamp()
        v = {"gec": gecikme(o.t, max(j["last_ok"] or 0, a), q, SA), "var": bool(ts), "metin": f"{'saat ' if g == tr.ymd(n) else ''}{saat(ts, o.su)} fiyatları" if ts else "", "neden": f"Son fiyat alımı {saat(j['last_ok'], o.su)}", "kural": kural}
        if not v["gec"] and ts and o.t - a > UZUN and o.t - ts > UZUN:
            v.update(gec=1 if o.t - ts < 2 * SA else 2, neden=f"Kaynak yanıt veriyor ama fiyatlar {saat(ts, o.su)} sonrasında değişmedi")
        return v
    bek = cal.last_expected_eod(an(o.t - SA))
    if not ts:
        return {"gec": 2, "var": False, "metin": "", "neden": "", "kural": kural}
    v = {"gec": 0 if g >= bek else 1, "var": True, "gun": g, "metin": f"piyasa kapalı, son kapanış {gunu(max(g, _bulten_gunu(b)))}", "neden": f"Eldeki fiyatlar {gunu(g)} gününden", "kural": kural}
    if v["gec"] and _bulten_gunu(b) >= bek:
        v["yedek"] = "gün sonu bülteni"
    return v


def _bulten(b: Depo, o: Ortam) -> dict:
    v = _gunluk(o, _bulten_gunu(b), SABAH, ad="bülten")
    if v["gec"] and tr.ymd(an(_zaman((b.saglik.get("isy.quote") or {}).get("as_of")))) >= cal.last_expected_eod(an(o.t - SABAH)):
        v["yedek"] = "İş Yatırım kapanış fiyatı"
    return v


def _endeks(b: Depo, o: Ortam) -> dict:
    i = inst.iid("IDX:XU100")
    r = mdb.tuples("SELECT d,src FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1", i) if i else []
    v = _gunluk(o, r[0][0] if r else 0, SABAH, ad="endeks kapanışı")
    if r and r[0][1] == 10:                                       # 10: İş Yatırım grafiği (bars.SRC), 8: borsanın kendi dosyası
        v["yedek"] = "İş Yatırım grafiği"
    return _birlikte(v, _isler_yas(b, o, ("uyelik",)))


def _grup(b: Depo, o: Ortam, on: str) -> tuple:
    """Dünya kotasyonlarının bir türü: (adet, en yeni fiyatın anı, son alımda bir saatten eski kalan)."""
    k = ("grup", on)
    if k not in b._m:
        b._m[k] = mdb.tuples("SELECT COUNT(*),MAX(ts),SUM(fetched<?) FROM quotes WHERE sym>=? AND sym<? AND src='CNBC'", min(b.son("dunya"), o.t) - SA, on + ":", on + ";")[0]
    return b._m[k]


def _piyasa_arasi(ts: float, t: float) -> float:
    """İki an arasında döviz ve vadeli piyasaların açık kaldığı süre: cuma 22:00 – pazar 22:00 UTC kapalıdır."""
    x, son = 0.0, min(t, ts + 14 * GUN)
    while ts < son:
        n = min(son, ts + SA)
        d = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        g = d.weekday() * 24 + d.hour
        x += 0 if 4 * 24 + 22 <= g < 6 * 24 + 22 else n - ts
        ts = n
    return x


def _kripto(b: Depo, o: Ortam) -> dict:
    n, ts = mdb.tuples("SELECT COUNT(*),MAX(ts) FROM quotes WHERE sym>='CRY:' AND sym<'CRY;'")[0]
    return _yas(o, b.son("kripto"), 10 * DK, SA, f"{n} para, en yenisi {saat(ts, o.su)}" if n else "")


def _dunya(*on: str, ad: str, piyasa: bool = False) -> Callable:
    def f(b: Depo, o: Ortam) -> dict:
        q = [_grup(b, o, x) for x in on]
        n, ts, eski = sum(x[0] for x in q), max((x[1] or 0 for x in q), default=0), sum(x[2] or 0 for x in q)
        v = _yas(o, b.son("dunya"), 15 * DK, 2 * SA, f"{n} {ad}, en yenisi {saat(ts, o.su)}" if n else "")
        if not n:
            return dict(v, var=False)
        if not v["gec"] and eski > n * 0.3:
            v.update(gec=1, neden=f"{n} {ad} içinden {eski} tanesi yenilenmiyor")
        if not v["gec"] and piyasa and _piyasa_arasi(ts, o.t) > 40 * SA:
            v.update(gec=1 if _piyasa_arasi(ts, o.t) < 80 * SA else 2, neden=f"Kaynak yanıt veriyor ama fiyatlar {saat(ts, o.su)} sonrasında değişmedi")
        return v
    return f


def _kap(b: Depo, o: Ortam) -> dict:
    ts = _zaman(b.val("SELECT ts FROM kap ORDER BY idx DESC LIMIT 1"))                 # sıra numarası zamanla artar
    return _yas(o, b.son("kap"), 20 * DK, 2 * SA, f"son bildirim {saat(ts, o.su)}" if ts else "", "Son başarılı yoklama")


def _haber(b: Depo, o: Ortam) -> dict:
    from ..sources.news import FEEDS, acik
    ks = acik()
    at = {k: b.kv("news:" + k) for k in ks}
    taze = [k for k, t in at.items() if o.t - t < 3 * SA]
    v = _yas(o, b.son("haber"), 2 * SA, GUN, f"{len(ks)} akıştan {len(taze)} tanesi yanıt veriyor")
    if not v["gec"] and v["var"] and len(taze) < len(ks) * 0.6:
        v.update(gec=1 if len(taze) >= 3 else 2, neden="Yanıt vermeyen yayınlar: " + ", ".join(FEEDS[k][0] for k in ks if k not in taze))
    return v


def _gecmis(b: Depo, o: Ortam) -> dict:
    """Dünya fiyat geçmişi arkada iner; iş her durumda tamamlanır, bu yüzden her serinin kendi yenilenme anına bakılır."""
    def olc():
        s = {"hist:" + r["sym"] for r in inst.world("W", "FX", "CMD", "RT", "CRY") if not (r["meta"].get("src") or "").startswith("=")}
        return sorted(t for k, t in mdb.tuples("SELECT k,fetched FROM kv WHERE k>='hist:' AND k<'hist;'") if k in s), len(s)
    at, n = _sakla("gecmis", 120, olc)
    eski = sum(o.t - t > 40 * SA for t in at)
    v = _yas(o, at[len(at) // 3] if at else 0, 40 * SA, 5 * GUN, f"{n} seriden {len(at) - eski} tanesi güncel", "Serilerin çoğu en son")
    if v["neden"]:
        v["neden"] = f"Serilerin çoğu en son {saat(at[len(at) // 3], o.su)} yenilendi"
    return v


def _makro(on: str) -> Callable:
    """Bir kaynağın makro serileri: her serinin kendi yenilenme süresi vardır (series.TTL)."""
    def f(b: Depo, o: Ortam) -> dict:
        rs = [r for r in mdb.tuples("SELECT id,freq,updated,last_d FROM series WHERE src>=? AND src<?", on + ":", on + ";") if r[0] in series.CAT]
        geri = [max(0.0, o.t - (u or 0) - series.TTL.get(f_, 43200)) for _, f_, u, _ in rs]              # süresi dolalı ne kadar oldu
        eski = [x for x in geri if x > 10 * SA]
        kural = "Serilerin beşte birinin yenilenme süresi on saatten çok geçerse sarı, yarısınınki dört günü geçerse kırmızı olur"
        if not rs:
            return {"gec": 2, "var": False, "metin": "", "neden": "", "kural": kural}
        g = 2 if sum(x > 4 * GUN for x in geri) * 2 >= len(rs) else 1 if len(eski) * 5 >= len(rs) else 0
        return {"gec": g, "var": True, "metin": f"{len(rs)} seriden {len(rs) - len(eski)} tanesi güncel, son gözlem {gunu(max(r[3] or 0 for r in rs))}", "neden": f"{len(rs)} seriden {len(eski)} tanesi yenilenemedi" if g else "", "kural": kural}
    return f


def _evds(b: Depo, o: Ortam) -> dict:
    v, k = _makro("evds")(b, o), b.saglik.get("evds") or {}
    if ariza(k) and v["gec"] < 2 and ((b.saglik.get("tcmb.kur") or {}).get("last_ok") or 0) > (k.get("last_ok") or 0):          # kur ekranı EVDS yerine sitedeki bülteni okumuş
        v["yedek"] = "resmî kurlarda TCMB'nin günlük kur bülteni"
    return v


def _tlref(b: Depo, o: Ortam) -> dict:
    return _gunluk(o, b.val("SELECT last_d FROM series WHERE id='TLREF'"), SABAH, 1, "TLREF")


def _cftc(b: Depo, o: Ortam) -> dict:
    m = re.search(rf"son rapor (\d+) ({'|'.join(tr.AY)}) (\d{{4}})", b.i("cot")["msg"] or "")           # derived.cot'un sonuç metni
    d = int(m[3]) * 10000 + (tr.AY.index(m[2]) + 1) * 100 + int(m[1]) if m else 0
    v = _yas(o, b.kv("cot:all"), 2 * GUN, 8 * GUN, f"son rapor {gunu(d)}" if d else "")
    gec = (an(o.t).date() - tr.to_date(d)).days if d else 0
    if gec > 17 and not v["gec"]:                                       # salı günkü durum cuma yayımlanır, tatilde birkaç gün kayar
        v.update(gec=1 if gec < 31 else 2, neden=f"Kaynak {gunu(d)} sonrasında yeni rapor yayımlamadı")
    return v


def _ulke(src: str) -> Callable:
    """Ülke karşılaştırmasının bir kaynaktan gelen parçaları; her birinin kendi yenilenme süresi vardır (ulke.parcalar)."""
    def f(b: Depo, o: Ortam) -> dict:
        ps = [(b.kv(k), gun * GUN) for k, gun, s, _, _ in ulke.parcalar() if s == src]
        geri = [(o.t - t) / g for t, g in ps if t]                                       # yaşı, süresinin katı olarak
        yok = len(ps) - len(geri) if (b.i("ulke")["last_end"] or 0) > max(t for t, _ in ps) else 0         # iş bitti ama hiç gelmeyen kaldı
        eski = sum(x > 1.6 for x in geri)
        n = eski + yok
        return {"gec": 0 if geri and not n else 2 if min(geri, default=9) > 4 else 1, "var": bool(geri), "son": max(t for t, _ in ps), "metin": f"{len(ps)} listeden {len(geri) - eski} tanesi güncel" if geri else "",
                "neden": f"{len(ps)} listeden {n} tanesi " + ("alınamadı" if yok else "yenilenemedi") if geri and n else "",
                "kural": "Bir listenin yaşı olağan süresinin bir buçuk katını geçerse sarı, hepsininki dört katını geçerse kırmızı olur"}
    return f


def _rip(b: Depo, o: Ortam) -> dict:
    return _yas(o, b.kv(f"rip:{an(o.t).year}"), 4 * GUN, 15 * GUN, f"{an(o.t).year} takvimi")


def _eurobond(b: Depo, o: Ortam) -> dict:
    k = b.val("SELECT MAX(k) FROM kv WHERE k>='eurobond:' AND k<'eurobond;'")
    return _gunluk(o, int(k[9:]) if k and k[9:].isdigit() else 0, SABAH, 1, "fiyat listesi")


def _hesap(b: Depo, o: Ortam) -> dict:
    d, t = b.val("SELECT MAX(d) FROM snap"), _bulten_gunu(b)
    at = b.val("SELECT fetched FROM files WHERE src='thb' AND d=?", t) or 0
    v = {"gec": 0, "var": bool(d), "gun": d, "metin": f"{gunu(d)} kapanışıyla hesaplandı" if d else "", "neden": "", "kural": "Yeni bülten geldikten sonra dört saat içinde hesaplanmazsa sarı, bir gün geçerse kırmızı olur"}
    if d and d < t and o.t - at > 4 * SA:
        v.update(gec=1 if o.t - at < GUN else 2, neden=f"{gunu(t)} bülteni geldi ama göstergeler hâlâ {gunu(d)} gününden", **{"is": [b.i("fotograf")]})
    return _birlikte(v, _isler_yas(b, o, ("karne", "strateji"))) if d else dict(v, gec=2)


# --- programın kendisi -----------------------------------------------------------------------------------------------------
def _p_internet(b: Depo, o: Ortam) -> dict:
    iyi = max((r for r in b.saglik.values() if r.get("last_ok")), key=lambda r: r["last_ok"], default=None)
    v = {"son": iyi["last_ok"] if iyi else 0.0, "metin": f"son yanıt {health.SOURCES.get(iyi['src'], (iyi['src'],))[0]}" if iyi else "", "kural": "Hiçbir kaynak yanıt vermiyorsa kırmızı olur; o sırada öteki ışıklar gri kalır"}
    if o.baglaniyor:
        return dict(_i(GRI, f"{ACILDI[o.olay]}; bağlantı bekleniyor", yap="Bir şey yapman gerekmiyor; birkaç dakikada gelmezse burada yazar."), **v)
    if o.kesik:
        return dict(_i(KIRMIZI, "Hiçbir kaynağa ulaşılamıyor", "Yeni fiyat, haber ve bildirim gelmez; ekranlar eldeki veriyi göstermeyi sürdürür.", "Kablosuz ağını ya da kabloyu denetle. Bağlantı gelince her şey kendiliğinden yenilenir."), **v)
    if o.mod in DURGUN:
        return dict(_i(GRI, {"cevrimdisi": "Program internete çıkmıyor (çevrimdışı kip)", "secim": "Veri kaynakları seçilene kadar program internete çıkmıyor"}.get(o.mod, "Bu pencere kendiliğinden internete çıkmıyor")), **v)
    if iyi and o.t - iyi["last_ok"] < 30 * DK:
        return dict(_i(YESIL), **v)
    if o.t - o.bas < YENI:
        return dict(_i(GRI, "İlk yanıt bekleniyor"), **v)
    if not sinama(b):
        return dict(_i(GRI, "Sık sorulan kaynakların hepsi ayarlardan kapalı; bağlantı ayrıca sınanmıyor"), kapali=True, **v)
    return dict(_i(SARI, "Yarım saattir hiçbir kaynaktan yanıt gelmedi", "Yeni veri gelmiyor olabilir.", "Tarayıcında başka bir site açılıyorsa birkaç dakika bekle; açılmıyorsa bağlantını denetle."), **v)


def _p_depo(b: Depo, o: Ortam) -> dict:
    x = b.i("yedek")
    mb = sum(f.stat().st_size for f in paths.DATA.glob("*.db*")) / 1048576
    v = {"metin": (f"{tr.fmt(mb, 0)} MB" if mb < 1000 else f"{tr.fmt(mb / 1024, 1)} GB") + (f", bütünlük denetimi {saat(x['last_ok'], o.su)}" if x.get("last_ok") else ""), "kural": "Dosya bozulursa ya da yazılamazsa kırmızı, açılışta onarıldıysa sarı olur"}
    for q in (mdb, udb):
        if q._mark().exists():
            return dict(_i(KIRMIZI, f"{q.path.name} dosyasında okunamayan bölümler var", "Bazı ekranlar eksik ya da hatalı açılabilir.", "Programı kapatıp yeniden aç; dosya kendiliğinden onarılır."), **v)
    if scheduler.unwritable:
        return dict(_i(KIRMIZI, f"Veritabanına yazılamıyor: {scheduler.unwritable}", "Yeni veri ve kişisel kayıtlar saklanamaz.", "Diskte yer aç, dosyayı kullanan başka bir program varsa kapat; sonra programı yeniden başlat."), **v)
    for q in (mdb, udb):
        if q.recovered:
            return dict(_u(q.recovered.rstrip("."), "Kişisel kayıtlarında eksik olabilir." if q is udb else "Eksilen günler kaynaktan yeniden iniyor.", "Portföyünü ve notlarını gözden geçir. Bu uyarı programı yeniden başlatınca kalkar." if q is udb else "Bir şey yapman gerekmiyor. Bu uyarı programı yeniden başlatınca kalkar."), **v)
    return dict(_i(YESIL), **v)


def _p_disk(b: Depo, o: Ortam) -> dict:
    bos = shutil.disk_usage(str(paths.DATA)).free / 1073741824
    v = {"metin": f"{tr.fmt(bos, 0 if bos >= 10 else 1)} GB boş", "kural": "2 GB'ın altında sarı, 500 MB'ın altında kırmızı olur"}
    if bos >= 2:
        return dict(_i(YESIL), **v)
    x = ("Yer bitince yeni veri ve kişisel kayıtlar yazılamaz.", "Kullanmadığın dosyaları silip çöp kutusunu boşalt.")
    return dict(_i(KIRMIZI, "Diskte yer kalmadı", *x) if bos < 0.5 else _u("Diskte yer azalıyor", *x), **v)


_IC = re.compile(r"^\w*(?:Error|Exception|Iteration|Exit)\b")       # programın kendi hatası; kaynak hataları Türkçe yazılır
_duraklama = [0.0]                                                  # döngünün durduğunun ilk görüldüğü an


def _durdu(o: Ortam) -> bool:
    """Zamanlayıcı üç dakikadır dönmüyor. Uykudan uyanınca ilk tura kadar da öyle görünür; bu yüzden iki bakış arasında en az 20 saniye aranır."""
    if o.mod != "acik" or scheduler.thread is None:
        return False
    if not scheduler.thread.is_alive():
        return True
    if o.simdi - scheduler.tick < 180:
        _duraklama[0] = 0.0
        return False
    _duraklama[0] = _duraklama[0] or o.simdi
    return o.simdi - _duraklama[0] > 20


def _p_isler(b: Depo, o: Ortam) -> dict:
    sur = [j for j in b.isler.values() if j["running"]]
    v = {"metin": f"{len(b.isler)} iş" + (f", {len(sur)} tanesi sürüyor" if sur else ""), "kural": "Zamanlayıcı durursa kırmızı; bir iş programın kendi hatası yüzünden üst üste başarısız olursa ya da takılırsa sarı olur"}
    if o.mod == "secim":
        return dict(_i(GRI, "Veri kaynakları seçilmedi", "Veriler ve alarmlar kendiliğinden yenilenmez.", _sonra((), o)), **v)
    if o.mod in DURGUN:
        neden = "Program çevrimdışı kipte açıldı" if o.mod == "cevrimdisi" else "Veriyi toplayan pencere kapanmış" if scheduler.mode == "baska" else "Bu pencere veri toplamadan açıldı (--no-jobs)"
        return dict(_i(GRI, neden, "Veriler ve alarmlar kendiliğinden yenilenmez; ekranlar eldeki veriyi gösterir.", "Programı kapatıp olağan biçimde yeniden aç."), **v)
    if _durdu(o):
        return dict(_i(KIRMIZI, "Zamanlayıcı durmuş", "Hiçbir veri kendiliğinden yenilenmez, alarmlar çalmaz.", "Programı kapatıp yeniden aç."), **v)
    bozuk = [j for j in b.isler.values() if j["status"] == "hata" and j["fails"] >= 2 and _IC.match(j["msg"])]
    takili = [j for j in sur if not j["heavy"] and j["status"] == "çalışıyor" and o.t - max(j["last_start"] or o.t, o.bas) > 2 * SA]          # uykuda geçen süre sayılmaz
    if bozuk or takili:
        return dict(_u("; ".join([f"“{j['title']}” işi programın kendi hatası yüzünden tamamlanamıyor" for j in bozuk[:3]] + [f"“{j['title']}” işi {sure(o.t - j['last_start'])} önce başladı, bitmedi" for j in takili[:3]]),
                       "O işin beslediği ekranlar eski kalır; ötekiler etkilenmez.", "Programı yeniden başlat. Sürerse güncelleme gerekir; hatanın metni Ayrıntı görünümünde."), **v)
    return dict(_i(YESIL), **v)


def _p_alarm(b: Depo, o: Ortam) -> dict:
    j = b.i("alarm")
    n, bad = udb.val("SELECT COUNT(*) FROM alerts WHERE active=1"), re.search(r"(\d+) alarm denetlenemedi", j.get("msg") or "")
    v = {"metin": f"{n} alarm kurulu" if n else "kurulu alarm yok", "kural": "Beş dakika denetlenmezse sarı, yarım saat denetlenmezse kırmızı; tek bir alarm bile denetlenemiyorsa sarı olur"}
    if o.mod in DURGUN:
        return dict(_i(GRI, "Veri toplanmadığı için alarmlar denetlenmiyor"), **v)
    g = gecikme(o.t, j.get("last_ok"), 5 * DK, 30 * DK)
    if not g and bad:
        return dict(_u(f"{bad[1]} alarm denetlenemiyor", "O alarm çalmaz; ötekiler etkilenmez.", "ALRT ekranında alarmın yanında nedeni yazar: düzelt ya da sil."), **v)
    if not g:
        return dict(_i(YESIL), **v)
    if _nefes([j], o) or not j.get("last_end"):
        return dict(_i(GRI, "Açılıştan sonraki ilk denetim bekleniyor"), **v)
    return dict(_i(SARI if g == 1 else KIRMIZI, f"Alarmlar en son {saat(j.get('last_ok'), o.su)} denetlendi" + (f" ({j['msg'].rstrip('.')})" if j.get("status") == "hata" and j.get("msg") else ""), "Kurduğun alarmlar geç çalar ya da çalmaz.", _sonra([j], o)), **v)


def _p_yedek(b: Depo, o: Ortam) -> dict:
    f, j = next(iter(db.daily_backups()), None), b.i("yedek")
    at = f.stat().st_mtime if f else 0.0
    v = {"son": at, "metin": f"son yedek {saat(at, o.su)}" if f else "", "kural": "Günlük yedek iki gün alınamazsa sarı, bir hafta alınamazsa kırmızı olur"}
    g = gecikme(o.t, at, 2 * GUN + 2 * SA, 7 * GUN)
    if not g:
        return dict(_i(YESIL), **v)
    if _nefes([j], o) or not f and not j.get("last_end"):
        return dict(_i(GRI, "Sıradaki yedek bekleniyor" if f else f"İlk yedek bugün alınacak, saat {S.bugun(13)}"), **v)
    neden = f"Son yedek {saat(at, o.su)}" if f else "Yedek klasöründe günlük yedek yok"
    return dict(_i(KIRMIZI if g == 2 and f else SARI, neden + (f" ({j['msg'].rstrip('.')})" if j.get("status") == "hata" and j.get("msg") else ""), "Dosya bozulursa son yedekten sonra girdiklerin geri getirilemez.", _sonra([j], o)), **v)


def _p_ekran(b: Depo, o: Ortam) -> dict:
    from ..fn import BROKEN
    r = mdb.row("SELECT v,fetched FROM kv WHERE k=?", EKRAN)
    x, at = (json.loads(r["v"]), r["fetched"]) if r else ({}, 0.0)
    v = {"son": at, "metin": (f"{x['n']} ekranın hepsi açılıyor" if not x["bad"] else f"{x['n']} ekrandan {x['n'] - len(x['bad'])} tanesi sorunsuz") + f", denetim {saat(at, o.su)}" if x else "", "kural": "Açılmayan ekran varsa kırmızı, içinde kusur bulunan ekran varsa sarı olur"}
    if BROKEN:
        return dict(_i(KIRMIZI, "Yüklenemeyen ekran dosyaları: " + "; ".join(f"{k}.py ({e})" for k, e in BROKEN.items()), "Bu dosyalardaki ekranlar komut satırında bulunmaz.", "Programı yeniden indir ya da güncelle."), **v)
    j = b.i("ekran")
    if j["running"]:
        return dict(_i(GRI, "Ekranlar şu an tek tek açılıyor" + (f", %{j['progress'] * 100:.0f}" if j.get("progress") else "")), **v)
    if not x:
        return dict(_i(GRI, "Henüz denetlenmedi; günde bir kendiliğinden denetlenir"), **v)
    cok, kus = [q for q in x["bad"] if q["cok"]], [q for q in x["bad"] if not q["cok"]]
    if cok or kus:
        q = cok or kus
        y = (("Açılmayan ekran: " if cok else "Kusurlu ekran: ") + "; ".join(f"{z['code']} ({z['why']})" for z in q[:4]) + (f" ve {len(q) - 4} ekran daha" if len(q) > 4 else ""), "Öteki ekranlar etkilenmez.", "Veri yenilenince düzelebilir; “şimdi dene” ile yeniden denetle. Sürerse güncelleme gerekir.")
        return dict(_i(KIRMIZI, *y) if cok else _u(*y), **v)
    if x.get("yarim"):
        return dict(_u(f"Denetim tamamlanamadı: {x['yarim']}", "", "“Şimdi dene” ile yeniden başlatabilirsin."), **v)
    if o.mod in ("acik", "baska") and o.t - at > 4 * GUN and o.t - o.bas > UZUN:
        return dict(_i(SARI, f"Son denetim {saat(at, o.su)}", "", _sonra([b.i("ekran")], o)), **v)
    return dict(_i(YESIL), **v)


def _p_kalite(b: Depo, o: Ortam) -> dict:
    j = b.i("kalite")
    d = b.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok' AND fetched<=?", j.get("last_ok") or 0)
    rs = mdb.tuples("SELECT src,key,reason FROM quarantine WHERE at>? ORDER BY id DESC LIMIT 200", o.t - 3 * GUN)
    v = {"metin": f"{gunu(d)} verisi {saat(j['last_ok'], o.su)} denetlendi" if d and j.get("last_ok") else "", "kural": "Son üç günde kurala uymayan kayıt bulunursa sarı olur; eksik kaydı gelip uyan listeden çıkar"}
    if not j.get("last_ok"):
        return dict(_i(GRI, f"Henüz denetlenmedi; her gün denetlenir, saat {S.bugun(19 + 40 / 60)}"), **v)
    if rs:                                                        # “THYAO@20261225” tek hissenin fiyat kaydıdır; anahtarında gün olmayan, eksik geldiği için yazılmayan listedir
        q, liste = list(dict.fromkeys(k.split("@")[0] for _, k, _ in rs if "@" in k)), list(dict.fromkeys((s, n) for s, k, n in rs if "@" not in k))
        neden = ([f"{len({k for _, k, _ in rs if '@' in k})} kayıt kurala uymuyor: {', '.join(q[:5])}" + (f" ve {len(q) - 5} hisse daha" if len(q) > 5 else "")] if q else []) + [f"{health.SOURCES.get(s, (s,))[0]} eksik liste gönderdi, eldeki korundu ({n})" for s, n in liste[:2]]
        return dict(_u(". ".join(neden), "Yalnız bu hisselerde sayı şüpheli olabilir." if q else "O listedeki son değişiklikler görünmez.",
                       "O hissenin sayısını KAP bildirimiyle karşılaştır; nedenleri Ayrıntı görünümündeki karantina tablosunda." if q else "Bir şey yapman gerekmiyor; sıradaki alımda yeniden denenecek."), **v)
    if gecikme(o.t, j["last_ok"], 2 * GUN + 2 * SA, 8 * GUN) and not _nefes([j], o):
        return dict(_i(SARI, f"Son denetim {saat(j['last_ok'], o.su)}", "", _sonra([j], o)), **v)
    return dict(_i(YESIL), **v)


# --- katalog ---------------------------------------------------------------------------------------------------------------
EKRAN = "durum:ekran:" + VERSION          # ekran denetiminin son sonucu (jobs/denetim.py); program güncellenince yeniden yapılır
GRUPLAR = ("Program", "Borsa İstanbul", "KAP ve haberler", "Dünya fiyatları", "Dünya borsaları", "Makro", "Fon ve eurobond", "Öteki")


class Satir(NamedTuple):
    id: str
    grup: str
    ad: str
    ne: str                              # ne işe yarar
    olc: Callable                        # (Depo, Ortam) → ölçü; Program grubunda ışığın kendisi
    kaynak: str = ""                     # ışığı belirleyen kaynak
    isler: Tuple[str, ...] = ()          # “şimdi dene” ilkini çalıştırır
    ekran: str = ""                      # beslediği ekranlar; bölümüyle açılan alt çizgiyle yazılır: AYAR_yedek
    etki: str = ""                       # gecikince ne olur
    yan: Tuple[str, ...] = ()            # yardımcı kaynaklar; ışığı değiştirmez, ayrıntıda görünür
    istek: bool = False                  # yalnız ilgili ekran açılınca alınır
    hafif: bool = False                  # “hepsini dene” yeşilken de dener: işi bir iki istekle biter, eksik geçmiş indirmez

    @property
    def ekranlar(self) -> List[str]:
        return [e.replace("_", " ") for e in self.ekran.split()]


def _i_yas(*ad: str, metin: Callable = lambda b: "", en_az: float = 0) -> Callable:
    return lambda b, o: _isler_yas(b, o, ad, metin(b), en_az)


def _etf(b: Depo, o: Ortam) -> dict:
    """İşin bitmesi yetmez, sırada beklerken de “tamam” der: fonların kaçının fiyatı kendi borsasının son kapanışından sonra alınmış? Kapanıştan sonra üç saat beklenir."""
    v = _isler_yas(b, o, ("etf",))

    def say() -> Tuple[int, int, int]:
        rs = [(borsa.of({"kind": k, "code": c, "grp": g}), at or 0) for k, c, g, at in mdb.tuples("SELECT i.kind,i.code,i.grp,q.fetched FROM wser w JOIN inst i ON i.id=w.inst LEFT JOIN quotes q ON q.sym=i.sym WHERE w.m='ETF' AND i.active=1")]
        kap = {k: borsa.last_close(x, an(o.t), 180).timestamp() for k, x in {x.id: x for x, _ in rs if x}.items()}
        return sum(x is not None for x, _ in rs), sum(at > 0 for x, at in rs if x), sum(at >= kap[x.id] for x, at in rs if x)
    n, q, taze = _sakla("etf", 600, say, b.i("etf")["last_end"])
    if q:
        v["metin"] = f"{tr.fmt(n, 0)} fondan {tr.fmt(taze, 0)} tanesi güncel"
    if n and not q:
        v.update(var=False, gec=2)
    elif not v["gec"] and taze < 0.8 * n:
        v.update(gec=1, neden=f"{tr.fmt(n - taze, 0)} fonun fiyatı son kapanıştan sonra alınamadı")
    return dict(v, kural="Kapanıştan üç saat sonra fonların beşte birinden çoğunun yeni fiyatı gelmemişse ya da alım işi iki saat bitmezse sarı, üç gün daha geçerse kırmızı olur")


def _is(ad: str, sari: float, kirmizi: float, metin: Callable = lambda b: "") -> Callable:
    return lambda b, o: _yas(o, b.son(ad), sari, kirmizi, metin(b))


def _istek(k: str, metin: Callable = lambda b: "") -> Callable:
    """Yalnız istenince alınan veri: elde kaydı var mı?"""
    return lambda b, o: {"gec": 0, "var": bool(b.val("SELECT 1 FROM kv WHERE k>=? AND k<? LIMIT 1", k, k + "~")), "metin": metin(b), "neden": "", "kural": "Son deneme başarısızsa sarı, elde hiç veri yokken üst üste başarısızsa kırmızı olur"}


def _mali_metin(b: Depo) -> str:
    n, p = b.val("SELECT COUNT(*) FROM fin_state WHERE last_ok>0") or 0, b.val("SELECT MAX(last_period) FROM fin_state")
    return f"{tr.fmt(n, 0)} şirket, son dönem {tr.month(p)}" if n and p else ""


def _adet(sql: str, ne: str, agir: bool = True) -> Callable[[Depo], str]:
    """“11.130 hisse”; ağır sayım on dakika saklanır."""
    def f(b: Depo) -> str:
        n = _sakla(sql, 600, lambda: mdb.val(sql, default=0)) if agir else b.val(sql)
        return f"{tr.fmt(n, 0)} {ne}" if n else ""
    return f


def _ceyrek(q: str) -> str:
    """2026q3 → Temmuz–Eylül 2026"""
    from .iceriden import ceyrek
    return ceyrek(q)


def _anahtar(on: str, ne: str) -> Callable[[Depo], str]:
    """Bu önekle saklanan değerlerin sayısı: “11 gösterge”"""
    return lambda b: (lambda n: f"{tr.fmt(n, 0)} {ne}" if n else "")(b.val("SELECT COUNT(*) FROM kv WHERE k>=? AND k<?", on, on + "~"))


def _icerik(k: str, f: Callable[[Any], str]) -> Callable[[Depo], str]:
    """Saklanan değeri özetleyen kısa söz."""
    def oku() -> str:
        try:
            return f(cache.read(k)[0])
        except (LookupError, TypeError, ValueError):
            return ""
    return lambda b: _sakla("icerik:" + k, 600, oku)


def _ppk_metin(v: list) -> str:
    d = min((x[0] for x in v if "Kararı" in x[1] and x[0] >= cal.today()), default=0)
    return f"sıradaki karar {gunu(d)}" if d else ""


KATALOG: Tuple[Satir, ...] = (
    Satir("internet", "Program", "İnternet bağlantısı", "Yeni verinin gelmesi için gerekli", _p_internet),
    Satir("depo", "Program", "Veritabanı", "Bütün verinin ve kişisel kayıtların dosyası", _p_depo, ekran="AYAR"),
    Satir("disk", "Program", "Disk alanı", "Yeni verinin ve yedeklerin sığması için", _p_disk),
    Satir("isler", "Program", "Arka plan işleri", "Veriyi zamanında toplayan zamanlayıcı", _p_isler, ekran="SRC"),
    Satir("alarm", "Program", "Alarm denetimi", "Kurduğun alarmların koşulunu yarım dakikada bir sınar", _p_alarm, isler=("alarm",), ekran="ALRT"),
    Satir("yedek", "Program", "Kişisel yedek", "Portföy, not ve alarmların günlük kopyası", _p_yedek, isler=("yedek",), ekran="AYAR_yedek"),
    Satir("ekran", "Program", "Ekranlar", "Programın bütün ekranlarını günde bir kez kendisi açıp sınar", _p_ekran, isler=("ekran",), ekran="HELP"),
    Satir("kalite", "Program", "Sayıların doğruluğu", "Son günün fiyatlarını kurallarla sınar; uymayanı ayırır", _p_kalite, isler=("kalite",), ekran="SRC"),

    Satir("kotasyon", "Borsa İstanbul", "Gün içi fiyatlar", "Hisse ve endeksler, 15 dakika gecikmeli", _kotasyon, "isy.quote", ("kotasyon",), "TOP BIST IMAP MOST PORT MON", "Fiyat, piyasa özeti ve portföy değeri geç yenilenir.", hafif=True),
    Satir("bulten", "Borsa İstanbul", "Gün sonu bülteni", "Resmî kapanış, hacim ve açığa satış", _bulten, "bist.thb", ("bulten", "gecmis"), "GP HP BRD SEAG COMP TA", "Son günün grafiği, hacmi ve açığa satışı eksik kalır.", hafif=True),
    Satir("endeks", "Borsa İstanbul", "Endeksler", "BIST endekslerinin kapanışı ve üyeleri", _endeks, "bist.endeks", ("endeks", "uyelik"), "BIST IMAP RRG SEKT", "Endeks grafiklerinin son günü ve üyelik değişiklikleri geç görünür.", ("isy.chart",), hafif=True),
    Satir("grafik", "Borsa İstanbul", "Gün içi grafik ve endeks geçmişi", "Dakikalık fiyat; endekslerin 1997'den bugüne kapanışı", _i_yas("endeks_yakin", "endeks_gecmis", metin=_anahtar("idxhist:", "endeksin geçmişi")), "isy.chart", ("endeks_yakin", "endeks_gecmis"), "GIP GP", "Gün içi grafik açılmayabilir."),
    Satir("hesap", "Borsa İstanbul", "Hesaplanan göstergeler", "Oranlar, puanlar, taramalar ve strateji tabloları", _hesap, "", ("fotograf", "karne", "strateji"), "EQS SKOR SEKT HARZ FKT STRS", "Tarayıcı ve puanlar bir önceki günün verisiyle görünür."),
    Satir("mali", "Borsa İstanbul", "Mali tablolar", "Bilanço, gelir tablosu ve nakit akışı", _is("mali", 12 * SA, 3 * GUN, _mali_metin), "isy.fin", ("mali", "mali_derin"), "FA RV DCF ERN SKOR", "Yeni açıklanan bilançolar oranlara geç yansır."),
    Satir("sermaye", "Borsa İstanbul", "Temettü ve sermaye artırımı", "Geçmiş ve yaklaşan temettü, bedelli, bedelsiz, hedef fiyat", _is("sermaye", 36 * SA, 5 * GUN, _adet("SELECT COUNT(*) FROM ca", "kayıt", False)), "isy.ca", ("sermaye",), "DVD CACS ANR", "Yeni kararlar takvimde ve düzeltilmiş fiyatlarda geç görünür."),
    Satir("yabanci", "Borsa İstanbul", "Yabancı payı", "Hisselerdeki yabancı yatırımcı oranı", lambda b, o: _gunluk(o, b.val("SELECT MAX(d) FROM yab"), SABAH, 1, "oranlar"), "isy.yab", ("yabanci",), "YAB", "Yabancı payı ekranı birkaç gün geriden gelir.", hafif=True),
    Satir("odunc", "Borsa İstanbul", "Ödünç pay piyasası", "Açığa satmak için ödünç alınan payın yıllık oranı ve açık ödünç", lambda b, o: _gunluk(o, b.val("SELECT MAX(d) FROM files WHERE src='acik' AND status='ok'"), SABAH, ad="ödünç verisi"), "takasbank", ("odunc",), "ACS", "Ödünç maliyeti ve açık ödünç son günü göstermez."),
    Satir("viop", "Borsa İstanbul", "VİOP", "Vadeli işlem ve opsiyonların gün sonu fiyatı", lambda b, o: _gunluk(o, b.val("SELECT MAX(d) FROM files WHERE src='viop' AND status='ok'"), SABAH, ad="bülten"), "bist.viop", ("viop",), "VIOP OMON", "Vadeli fiyatlar ve açık pozisyon son günü göstermez."),
    Satir("tahvil", "Borsa İstanbul", "Tahvil ve bono", "Borsada işlem gören tahvillerin fiyat ve getirisi", lambda b, o: _gunluk(o, b.val("SELECT MAX(d) FROM ttb"), SABAH, ad="bülten"), "bist.ttb", ("tahvil",), "BOND YAS", "Tahvil fiyatları ve getiri eğrisi son günü göstermez."),
    Satir("referans", "Borsa İstanbul", "TLREF, genel kurul ve halka arz", "Gecelik referans faiz, genel kurul ve ilk işlem günleri", _tlref, "bist.ref", ("makro",), "CACS BTST CORR", "Referans faiz birkaç gün eski kalır; hesaplar son bilinen değerle yapılır."),
    Satir("arz", "Borsa İstanbul", "Halka arz başvuruları", "SPK'da ilk halka arz için sıra bekleyen şirketler", _is("arz", 3 * GUN, 10 * GUN, _icerik("spk:arz", lambda v: f"liste {tr.day(v['gun'])}")), "spk", ("arz",), "HARZ", "Yeni başvurular geç görünür."),
    Satir("tahmin", "Borsa İstanbul", "Analist tahminleri", "Aracı kurumların kâr ve hedef fiyat beklentisi", _i_yas("tahmin", metin=_anahtar("card:", "şirket")), "isy.quote", ("tahmin",), "EE ANR", "Beklentiler birkaç gün eski kalır."),

    Satir("kap", "KAP ve haberler", "KAP bildirimleri", "Şirketlerin resmî açıklamaları, dakikada bir yoklanır", _kap, "kap", ("kap",), "KAP TOP", "Yeni bildirimler geç görünür, bildirim alarmları geç çalar.", hafif=True),
    Satir("kap_arsiv", "KAP ve haberler", "KAP arşivi, ortaklar ve künyeler", "Geçmiş bildirimler, içeriden alım satım, ortaklık yapısı", _i_yas("kap_gecmis", "kap_islem", "kap_ortak", "kap_tms", "sirket", metin=_adet("SELECT COUNT(*) FROM kap", "bildirim")), "kap", ("kap_islem", "kap_gecmis", "kap_ortak", "kap_tms", "sirket"), "ICR ORT DES", "Ortaklık ve içeriden işlem bilgileri birkaç gün geriden gelir."),
    Satir("nabiz", "KAP ve haberler", "Şirketlerin aylık sayıları", "KAP'ta her ay bildirilen yolcu, prim ve satış adedi", _i_yas("nabiz", metin=_adet("SELECT COUNT(*) FROM nabiz WHERE k='-'", "bildirim")), "kap", ("nabiz",), "NABIZ", "Son ayın sayıları geç görünür."),
    Satir("haber", "KAP ve haberler", "Haberler", "Türkçe ve İngilizce ekonomi yayınları", _haber, "haber", ("haber",), "N TOP", "Son haberler eksik kalır.", ("hgoogle", "hinvesting", "hft"), hafif=True),

    Satir("dunya", "Dünya fiyatları", "Dünya endeksleri ve faizler", "Borsa endeksleri, devlet tahvili faizleri", _dunya("W", "RT", ad="gösterge"), "cnbc.quote", ("dunya",), "WEI MKT GC", "Dünya endeksleri ve faizler eski kalır.", hafif=True),
    Satir("doviz", "Dünya fiyatları", "Döviz", "TL kurları, çaprazlar ve resmî kurlar", _dunya("FX", ad="kur", piyasa=True), "cnbc.quote", ("dunya",), "FX PORT", "Kurlar ve TL'ye çevrilen bütün tutarlar eski kalır."),
    Satir("emtia", "Dünya fiyatları", "Emtia ve altın", "Altın, petrol, metal ve tarım ürünleri", _dunya("CMD", ad="ürün", piyasa=True), "cnbc.quote", ("dunya",), "EMT", "Altın, petrol ve öteki emtia fiyatları eski kalır."),
    Satir("kripto", "Dünya fiyatları", "Kripto paralar", "Anlık fiyatlar, günün her saati", _kripto, "binance", ("kripto",), "KRP", "Kripto fiyatları eski kalır.", hafif=True),
    Satir("kripto_deger", "Dünya fiyatları", "Kripto piyasa değerleri", "Toplam değer, sıralama ve payları", _istek("crypto:", _icerik("crypto:global", lambda v: f"toplam {tr.fmt(v['mcap'] / 1e12, 2)} trilyon dolar")), "coingecko", (), "KRP", "Kripto ekranında sıralama ve piyasa değeri görünmez.", istek=True, hafif=True),
    Satir("dunya_gecmis", "Dünya fiyatları", "Dünya fiyat geçmişi", "Endeks, kur, emtia ve faizlerin uzun geçmişi", _gecmis, "cnbc.chart", ("dunya_gecmis",), "GP CORR SPRD HVT", "Bu grafiklerin son günleri eksik kalır.", ("yahoo", "binance", "ecb", "evds", "fred")),
    Satir("dizin", "Dünya fiyatları", "Dünya şirket dizini", "Şirketlerin adı, ülkesi, sektörü ve tanıtımı", _i_yas("dizin", "abd", metin=_adet("SELECT COUNT(*) FROM inst WHERE kind IN ('US','INT') AND active=1", "şirket")), "findb", ("abd", "dizin"), "BORS EQS DES", "Yeni halka arzlar ve kod değişiklikleri geç görünür.", ("nasdaq.sym", "twelve", "yahoo")),
    Satir("dunya_uyelik", "Dünya fiyatları", "Dünya endekslerinin üyeleri", "S&P 500, DAX, Nikkei 225 gibi endekslere giren şirketler; listeler ayda bir yenilenir", _i_yas("dunya_uyelik", metin=_anahtar("uye:", "endeks")), "wiki", ("dunya_uyelik",), "IMOV MOST IMAP BRD EQS", "Endekslere giren ve çıkan şirketler geç görünür; ağırlık ve katkı eski listeyle hesaplanır."),
    Satir("yabanci_gecmis", "Dünya fiyatları", "Yabancı hisselerin geçmişi", "Bir yıllık kapanışlar; getiri ve oynaklık için", _i_yas("borsa_gecmis", metin=_adet("SELECT COUNT(*) FROM wser WHERE d IS NOT NULL", "hisse"), en_az=36 * SA), "yahoo", ("borsa_gecmis",), "GP COMP HP EQS BORS", "Yabancı hisselerin dönem getirileri eksik kalır.", ("cnbc.chart",)),
    Satir("yabanci_mali", "Dünya fiyatları", "Yabancı şirketlerin mali tabloları", "Bilanço ve oranlar, büyük şirketlerden başlayarak", _i_yas("borsa_oran", metin=_adet("SELECT COUNT(*) FROM wfin", "şirket"), en_az=36 * SA), "yahoo", ("borsa_oran",), "FA RV DCF ERN SKOR DVD", "Yabancı şirketlerin oranları eski kalır."),

    Satir("etf", "Dünya fiyatları", "Dünya borsa fonları", "ABD ve Avrupa'dan seçilmiş fonların kapanışı ve dağıtımları", _etf, "cnbc.quote", ("etf",), "ETFS", "Fonların fiyatı ve getirisi bir önceki kapanışta kalır.", ("yahoo", "findb")),

    Satir("borsalar", "Dünya borsaları", "Kapanış fiyatlarının alınması", "Her borsa kapandıktan yarım saat sonra bütün hisseleri alınır", _is("borsalar", 3 * SA, 2 * GUN), "cnbc.quote", ("borsalar",), "BORS EQS TOP", "Yeni kapanan borsaların fiyatları geç gelir.", ("yahoo",)),

    Satir("sec", "Dünya borsaları", "ABD'nin resmî şirket kayıtları", "Bildirimler, bilanço günleri ve mali tablolar; şirketin ekranı açılınca alınır", _istek("sec:", _anahtar("sec:dos:", "şirket")), "sec", (), "ERN FA", "ABD şirketlerinin resmî kayıtları son alınan haliyle kalır.", istek=True, hafif=True),
    Satir("yonetici", "Dünya borsaları", "ABD'de yöneticilerin alış ve satışları", "Kurumun üç ayda bir yayımladığı toplu dosya; ABD borsalarını izlemiyorsan alınmaz", _is("yonetici", 8 * GUN, 30 * GUN, _icerik("sahip:345", lambda v: f"son dönem {_ceyrek(v['q'])}")), "sec", ("yonetici",), "ICR", "Yöneticilerin aldığı hisselerin listesi bir önceki çeyrekte kalır."),
    Satir("unluler", "Dünya borsaları", "Ünlü yatırımcıların portföyleri", "Buffett'ın, Ackman'ın ve ötekilerin çeyrek sonu bildirimleri; ortaklar ekranı açılınca alınır", _istek("sahip:13f:", _anahtar("sahip:13f:", "portföy")), "sec", (), "ORT", "Portföyler bir önceki çeyrekte kalır.", istek=True, hafif=True),
    Satir("teslim", "Dünya borsaları", "ABD'de teslim edilemeyen hisseler", "Takas gününde karşı tarafa verilemeyen paylar, iki haftada bir; açığa satış ekranı açılınca alınır", _istek("sahip:ftd", _anahtar("sahip:ftd", "dosya")), "sec", (), "ACS", "Teslim edilemeyen paylar bir önceki dönemde kalır.", istek=True, hafif=True),
    Satir("aciga_us", "Dünya borsaları", "ABD'de açığa satılmış paylar", "Aracı kurumların iki haftada bir bildirdiği toplam; koşulu yalnız ticari olmayan kullanıma izin verdiği için kapalı gelir", _istek("sahip:finra", _anahtar("sahip:finra", "dosya")), "finra", (), "ACS", "Açığa satılmış pay sayısı bir önceki dönemde kalır.", istek=True, hafif=True),
    Satir("aciga_fr", "Dünya borsaları", "Fransa'da düşüşe oynayan fonlar", "Sermayenin %0,5'ini aşan açık pozisyonlar, fonun adıyla; açığa satış ekranı açılınca alınır", _istek("sahip:aciga:FR", _anahtar("sahip:aciga:FR", "liste")), "amf", (), "ACS", "Fransa'daki açık pozisyonlar eski kalır.", istek=True, hafif=True),
    Satir("aciga_se", "Dünya borsaları", "İsveç'te düşüşe oynayan fonlar, yönetici işlemleri", "Sermayenin %0,5'ini aşan açık pozisyonlar ve yöneticilerin bildirdiği işlemler; ekranı açılınca alınır", _istek("sahip:aciga:SE", _anahtar("sahip:aciga:SE", "liste")), "fi", (), "ACS ICR", "İsveç'teki açık pozisyonlar ve yönetici işlemleri eski kalır.", istek=True, hafif=True),
    Satir("aciga_no", "Dünya borsaları", "Norveç'te düşüşe oynayan fonlar", "Sermayenin %0,5'ini aşan açık pozisyonlar, fonun adıyla; açığa satış ekranı açılınca alınır", _istek("sahip:aciga:NO", _anahtar("sahip:aciga:NO", "liste")), "ssr", (), "ACS", "Norveç'teki açık pozisyonlar eski kalır.", istek=True, hafif=True),
    Satir("bafin", "Dünya borsaları", "Almanya'da yönetici işlemleri ve büyük ortaklar", "Yöneticilerin kendi hisselerindeki işlemleri, oy hakkının %3'ünü aşan ortaklar; ekranı açılınca alınır", _istek("sahip:av:", _anahtar("sahip:av:DE", "liste")), "bafin", (), "ICR ORT", "Almanya'daki yönetici işlemleri ve ortaklar eski kalır.", istek=True, hafif=True),
    Satir("borc", "Dünya borsaları", "Borç takvimleri", "ABD şirketlerinin borcunun hangi yıl dolduğu haftada bir, borsaların listesi her gün hesaplanır", _is("borc", 3 * GUN, 10 * GUN), "sec", ("borc",), "BORC", "Kasası bir yıllık borcuna yetmeyen şirketlerin listesi eski kalır."),

    Satir("evds", "Makro", "TCMB ve TÜİK serileri", "Enflasyon, faiz, rezerv, kredi, büyüme ve resmî kurlar", _evds, "evds", ("makro",), "MAC ECST EVDS SERI REEL", "Son açıklanan makro veriler geç görünür.", ("tcmb.kur",)),
    Satir("fred", "Makro", "ABD ve dünya serileri", "ABD enflasyonu, istihdamı, faizleri", _makro("fred"), "fred", ("makro",), "MAC GC SERI", "Son açıklanan ABD verileri geç görünür."),
    Satir("takvim", "Makro", "Haftalık ekonomik takvim", "Bu haftanın dünya veri açıklamaları ve beklentiler", lambda b, o: _yas(o, b.kv("takvim"), 30 * SA, 5 * GUN, _icerik("takvim", lambda v: f"{len(v)} açıklama")(b)), "takvim", ("takvim",), "ECO", "Takvimde yeni beklentiler ve açıklanan değerler eksik kalır.", hafif=True),
    Satir("rip", "Makro", "Resmî istatistik takvimi", "TÜİK, TCMB ve bakanlıkların yayın günleri", _rip, "rip", ("takvim",), "ECO", "Türkiye'nin veri açıklama günleri eski listeden gösterilir."),
    Satir("ppk", "Makro", "Faiz kararı takvimi", "TCMB'nin toplantı ve karar günleri, iki haftada bir", lambda b, o: _yas(o, b.kv("tcmb:takvim"), 17 * GUN, 60 * GUN, _icerik("tcmb:takvim", _ppk_metin)(b)), "tcmb.makro", ("takvim",), "ECO REEL", "Yeni toplantı günleri eksik kalabilir."),
    Satir("faizyol", "Makro", "Faiz beklentileri", "Fed, ECB ve İngiltere için vadeli, takas, anket ve tahvil eğrileri", _i_yas("faizyol", metin=_anahtar("faizyol:", "veri dizisi")), "nyfed", ("faizyol",), "WIRP", "Toplantı beklentileri son alınan hâliyle kalır.", ("ecb.veri", "hazine", "boe", "cnbc.quote", "cnbc.chart")),
    Satir("cftc", "Makro", "Vadeli pozisyonlar (COT)", "ABD'de büyük oyuncuların haftalık pozisyonu", _cftc, "cftc", ("cot",), "COT", "Haftalık pozisyon raporu bir hafta geriden gelir.", hafif=True),
    Satir("ulke_faiz", "Makro", "Ülkelerin faizi ve enflasyonu", "Merkez bankalarının politika faizleri, aylık enflasyon", _ulke("evds"), "evds", ("ulke",), "WECO", "Ülke karşılaştırmasında son faiz kararları ve enflasyon geç görünür."),
    Satir("imf", "Makro", "IMF tahminleri", "Ülkelerin büyüme, enflasyon ve borç tahminleri, ayda bir", _ulke("imf"), "imf", ("ulke",), "ECFC WECO ECST", "Tahminler son indirilen halleriyle kalır.", hafif=True),
    Satir("wb", "Makro", "Dünya Bankası istatistikleri", "Ülkelerin uzun dönem göstergeleri, ayda bir", _ulke("worldbank"), "worldbank", ("ulke",), "ECST WECO", "Ülke istatistikleri son indirilen halleriyle kalır.", hafif=True),

    Satir("fon", "Fon ve eurobond", "Fon getirileri", "Yatırım, emeklilik ve borsa fonlarının dönem getirileri", _is("fon", 30 * SA, 5 * GUN, _adet("SELECT COUNT(*) FROM funds", "fon", False)), "tefas", ("fon",), "FON", "Fon karşılaştırmaları eski getirilerle görünür.", hafif=True),
    Satir("fon_buyukluk", "Fon ve eurobond", "Fon büyüklüğü ve para girişi", "Günlük fiyat, yatırımcı sayısı, varlık dağılımı", lambda b, o: _gunluk(o, b.val("SELECT MAX(d) FROM files WHERE src='fon_gun' AND status='ok'"), SABAH, 1, "fon verisi"), "tefas", ("fon_gunluk",), "FON", "Para girişi ve büyüklükler birkaç gün geriden gelir."),
    Satir("fon_rapor", "Fon ve eurobond", "Fonların portföy raporları", "Hangi fon hangi hisseyi kaçtan tutuyor; ayda bir, KAP'tan", _i_yas("fon_rapor", metin=_icerik("pdr:durum", lambda v: f"{tr.month(v['ym'])}, {tr.fmt(v['n'], 0)} fon")), "kap", ("fon_rapor",), "TUTAN FON", "Fonların tuttuğu hisseler bir önceki raporla görünür."),
    Satir("eurobond", "Fon ve eurobond", "Eurobondlar", "Hazine'nin dolar ve avro tahvilleri", _eurobond, "ziraat", ("eurobond",), "EUB", "Eurobond fiyatları birkaç gün geriden gelir.", hafif=True),
)
BY = {s.id: s for s in KATALOG}
# Kaynak → onu alan işler. Boş olan yalnız ekran açılınca alınır.
ALAN: Dict[str, Tuple[str, ...]] = {
    "bist.thb": ("bulten", "gecmis"), "bist.endeks": ("endeks", "uyelik"), "bist.viop": ("viop",), "bist.ttb": ("tahvil",), "bist.ref": ("makro",),
    "isy.quote": ("kotasyon", "tahmin"), "isy.chart": ("endeks_yakin", "endeks_gecmis"), "isy.fin": ("mali", "mali_derin"), "isy.ca": ("sermaye",), "isy.yab": ("yabanci",),
    "takasbank": ("odunc",), "spk": ("arz",), "kap": ("kap", "kap_gecmis", "kap_islem", "kap_ortak", "kap_tms", "sirket", "nabiz", "fon_rapor"), "haber": ("haber",), "hinvesting": ("haber",), "hft": ("haber",), "hgoogle": (),
    "cnbc.quote": ("dunya", "borsalar", "etf", "faizyol"), "cnbc.chart": ("dunya_gecmis", "borsa_gecmis", "etf", "faizyol"), "yahoo": ("borsalar", "borsa_gecmis", "borsa_oran", "etf", "dunya", "dunya_gecmis"), "binance": ("kripto", "dunya_gecmis"), "ecb": ("dunya_gecmis",), "coingecko": (),
    "findb": ("dizin", "etf"), "twelve": ("dizin",), "nasdaq.sym": ("abd",), "wiki": ("dunya_uyelik",), "sec": ("yonetici", "borc"), "finra": (), "amf": (), "fi": (), "ssr": (), "bafin": (),
    "evds": ("makro", "takvim", "dunya_gecmis", "ulke"), "fred": ("makro", "takvim", "dunya_gecmis"), "tcmb.kur": (), "tcmb.makro": ("takvim",), "takvim": ("takvim",), "rip": ("takvim",), "cftc": ("cot",), "nyfed": ("faizyol",), "ecb.veri": ("faizyol",), "hazine": ("faizyol",), "boe": ("faizyol",), "worldbank": ("ulke",), "imf": ("ulke",),
    "tefas": ("fon", "fon_gunluk"), "ziraat": ("eurobond",),
}


def sinama(b: Depo) -> List[str]:
    """İnternet bağlantısını sınayan iş: beş dakikada birden sık çalışan, kaynağı açık ilk iş."""
    return next(([a] for a, k in (("kripto", "binance"), ("dunya", "cnbc.quote"), ("kap", "kap")) if k not in b.kapali), [])


def grup_adi(src: str) -> str:
    """Kaynağın ayarlarda görünen ortak adı: isy.quote → İş Yatırım"""
    return kaynak.ad(src)


def _kapali(src: str, yedek: str = "") -> dict:
    return kapali(grup_adi(src), yedek, kaynak.yok(src))


def besler(src: str) -> List[str]:
    """Kaynağın beslediği ekranlar."""
    return list(dict.fromkeys(e for s in KATALOG if src in (s.kaynak,) + s.yan for e in s.ekranlar))


def oteki() -> List[Satir]:
    """Katalogda yeri olmayan iş: yeni eklenen bir iş sessizce denetimsiz kalmasın."""
    var = {a for s in KATALOG for a in s.isler}
    return [Satir("is:" + j.name, "Öteki", j.title, "Arka plan işi", _i_yas(j.name), "", (j.name,), "", "Bu işin beslediği ekranlar eski kalır.") for j in scheduler.jobs.values() if j.name not in var]


# --- toplama ---------------------------------------------------------------------------------------------------------------
_depo: Dict[str, tuple] = {}
_kilit = threading.RLock()


def _sakla(k: str, ttl: float, f: Callable, iz: Any = None) -> Any:
    """Ağır sayım ttl saniye saklanır; depo ya da iz değişince beklemeden yenilenir."""
    x, iz = _depo.get(k), (str(mdb.path), iz)
    if not x or x[0] != iz or not 0 <= time.time() - x[1] < ttl:
        x = _depo[k] = (iz, time.time(), f())
    return x[2]


def unut() -> None:
    _depo.clear()


def _bas(acilis: Optional[float], uyanis: Optional[float], baglanti: Optional[float]) -> Tuple[float, str]:
    """Bu üçünün en yenisi: (an, hangisi)"""
    return max(((acilis or 0.0, "acilis"), (uyanis or 0.0, "uyanis"), (baglanti or 0.0, "baglanti")), key=lambda x: x[0])


def ortam(b: Depo) -> Ortam:
    """Şimdiki koşullar. Veri toplanmıyorsa ışıklar toplamanın sürdüğü son ana göre hesaplanır; yoksa kapalı kalan her saat arıza gibi görünürdü."""
    now, s = time.time(), scheduler
    if kaynak.bekler():
        return Ortam(now, now, "secim")
    r = mdb.row("SELECT v,fetched FROM kv WHERE k=?", PULSE)
    p = json.loads(r["v"]) if r else {}
    if s.mode == "acik":
        bas, olay = _bas(s.up, s.woke, health.back)
        if s.thread and s.thread.is_alive() and now - s.tick > SLEPT and not _durdu(Ortam(now, now)):          # yeni uyandı, zamanlayıcı daha fark etmedi
            bas, olay = now, "uyanis"
        o = Ortam(now, now, "acik", bas, olay=olay)
    elif r and s.mode != "cevrimdisi" and -120 < now - r["fetched"] < 180:
        bas, olay = _bas(p.get("up"), p.get("woke"), p.get("back"))
        o = Ortam(now, now, "baska", bas, olay=olay)
        for j in b.isler.values():
            j["running"] = j["running"] or j["status"] == "çalışıyor"
    else:
        ref = r["fetched"] if r and r["fetched"] <= now + 120 else b.i("alarm")["last_end"] or max((j["last_end"] or 0 for j in b.isler.values() if (j["last_end"] or 0) <= now + 120), default=0)
        return Ortam(min(ref, now), now, "cevrimdisi" if s.mode == "cevrimdisi" else "kapali", max(p.get("up") or 0, p.get("woke") or 0) if r else 0.0)
    return o._replace(kesik=kesik((r for k, r in b.saglik.items() if k not in b.kapali), now, o.bas))


def _satir(s: Satir, b: Depo, o: Ortam) -> dict:
    """Satırın ekrana giden hali."""
    js = [b.isler[a] for a in s.isler if a in b.isler]
    k = b.saglik.get(s.kaynak)
    try:
        if s.grup == "Program":
            v = s.olc(b, o)
            q = {x: v.pop(x) for x in ("renk", "neden", "etki", "yap", "kapali", "uyari") if x in v}
        else:
            v = s.olc(b, o)
            q = _kapali(s.kaynak, v.get("yedek") or "") if s.kaynak in b.kapali else isik({"kaynak": k, "ad": health.SOURCES.get(s.kaynak, (s.kaynak,))[0], "is": js, "veri": v, "etki": s.etki, "istek": s.istek, "bekle": b.bekle((s.kaynak,)) if s.kaynak else 0}, o)
    except sqlite3.DatabaseError:
        raise
    except Exception as e:                                         # tek satırın ölçüsü bozulursa sayfanın kalanı görünmeye devam eder
        log.exception("Durum ölçüsü %s", s.id)
        v, q = {}, _u(f"Bu denetim çalışmadı ({type(e).__name__})", "", "Programı güncelle.")
    son, isin = (k or {}).get("last_ok") or 0, max((j["last_ok"] or 0 for j in js), default=0)
    son = v["son"] if "son" in v else min(son, isin) if son and js else son or isin           # kaynağı başka işler de kullanıyor olabilir; iş de yeni bir şey istemeden “tamam” diyebilir
    at = 0 if q.get("kapali") else min((j["next_run"] for j in js[:1] if j["next_run"]), default=0)
    isler = [j["name"] for j in js] or (sinama(b) if s.id == "internet" else [])
    return dict(q, id=s.id, grup=s.grup, ad=s.ad, ne=s.ne, veri=v.get("metin") or "", kural=v.get("kural") or "", son=min(son, o.simdi) or None, sira=max(at, o.simdi) if at and o.mod in ("acik", "baska") else None, surer=any(j["running"] for j in js), ekran=s.ekranlar, istek=s.istek and not q.get("kapali"),
                kaynak=[x for x in (s.kaynak,) + s.yan if x], isler=isler, gecen=[j["name"] for j in v.get("is") or []], eski=bool(v.get("gec")), dene=bool(isler or s.id in DENE) and not q.get("kapali"))


def _borsa_olc(b, t: float) -> dict:
    """Borsanın hisselerinin fiyat durumu. Kapanıştan sonra üç saat beklenir: borsalar sırayla alınıyor."""
    kap = borsa.last_close(b, an(t), 180)
    k = kap.timestamp()
    rs = mdb.tuples("""SELECT COALESCE(json_extract(q.extra,'$.ld'),0),COUNT(*),COUNT(q.sym),SUM(q.fetched>=?),MAX(q.ts),MAX(q.fetched) FROM inst i LEFT JOIN quotes q ON q.sym=i.sym
                       WHERE i.kind=? AND i.grp=? AND i.active=1 GROUP BY 1""", k, *yurtdisi._grp(b.id))
    n, q, taze = sum(r[1] for r in rs), sum(r[2] for r in rs), sum(r[3] or 0 for r in rs)
    top, gun = 0, 0
    for r in sorted(((r[0] or (borsa.day_of(b, r[4]) if r[4] else 0)), r[2]) for r in rs if r[2])[::-1]:
        top += r[1]
        gun = r[0]
        if top * 5 >= q:
            break
    x, bek, idx = mdb.tuples("SELECT json_extract(extra,'$.ld'),ts FROM quotes WHERE sym=?", b.idx) if b.idx else [], tr.ymd(kap), 0
    if x:
        idx = x[0][0] or (borsa.day_of(b, x[0][1]) if x[0][1] else 0)
        if idx > bek:                                             # bugünün seansı sürüyor; endeksin önceki günlerde işlem görüp görmediğini kendi geçmişi söyler
            idx = mdb.val("SELECT MAX(d) FROM bars WHERE inst=? AND d<=?", inst.iid(b.idx) or 0, bek) or 0
    return {"id": b.id, "n": n, "q": q, "taze": taze, "gun": gun, "idx": idx, "bek": bek, "at": max((r[5] or 0 for r in rs), default=0), "bitti": (mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + b.id) or 0) >= k}


def borsa_satirlari(b: Depo, o: Ortam) -> List[dict]:
    """51 borsanın kutuları. Sayım on dakika saklanır; bir borsanın toplu alımı bitince hemen yenilenir."""
    iz = mdb.val("SELECT COUNT(*)||':'||COALESCE(MAX(fetched),0) FROM kv WHERE k>='wq:' AND k<'wq;'")
    ref = o.t if o.mod in ("acik", "baska") else -o.t
    say = _sakla("borsa", 600, lambda: [_borsa_olc(q, o.t) for q in borsa.every() if q.id != "TR"], (iz, int(ref // 600)))
    fav, out = yurtdisi.followed(), []
    g, tr_, n = _bulten_gunu(b), borsa.need("TR"), b.val("SELECT COUNT(*) FROM inst WHERE kind='EQ' AND active=1") or 0
    if n:
        v = _bulten(b, o)
        q = _kapali("bist.thb", v.get("yedek") or "") if "bist.thb" in b.kapali else isik({"kaynak": b.saglik.get("bist.thb"), "ad": "Borsa İstanbul bülteni", "is": [b.isler[a] for a in ("bulten",) if a in b.isler], "veri": v, "etki": BY["bulten"].etki}, o)
        c = mdb.val("SELECT COUNT(*) FROM bist t JOIN inst i ON i.id=t.inst WHERE t.d=? AND i.kind='EQ'", g, default=0)
        out.append(dict(q, id="TR", cmd="MKT m=TR", ad=tr_.country, bolge=tr_.region, gun=g, n=n, oran=min(1.0, c / n), at=None))
    for x in say:
        m = borsa.need(x["id"])
        ks = [k for k, var in (("cnbc.quote", m.cnbc), ("yahoo", m.served)) if var]                       # borsanın fiyatını veren kaynaklar
        q = kapali(" ve ".join(grup_adi(k) for k in ks), yok=all(kaynak.yok(k) for k in ks)) if b.kapali.issuperset(ks) else borsa_isik(dict(x, b=m, onemli=m.id == "US" or m.id in fav, kisik=not b.kapali.isdisjoint(ks), **{"is": b.isler.get("borsalar")}), o)
        out.append(dict(q, id=m.id, cmd="MKT m=" + m.id, ad=m.country, bolge=m.region, gun=x["gun"], n=x["n"], oran=x["taze"] / x["n"] if x["n"] else None, at=x["at"] or None, yok=x["n"] - x["q"] if x["q"] else 0, dene=q["renk"] in (SARI, KIRMIZI) and _yarim(x) and not x["bitti"]))
    return out


def saatlik(iyi: int, kotu: int, acik: bool, net: int = 0) -> str:
    """Bir saatin durumu: y alındı, s aksadı, r alınamadı, n internet yoktu, b denenmedi, k program kapalıydı."""
    if iyi or kotu:
        return "y" if kotu < 0.2 * (iyi + kotu) else "s" if iyi and kotu < 0.8 * (iyi + kotu) or not iyi and kotu < 2 else "r"
    return "n" if net else "b" if acik else "k"


def seritler(saatler: int = 48, simdi: float = 0.0) -> dict:
    """Son saatlerin özeti: {"bas": ilk saat (unix // 3600), "acik": programın kendi şeridi, "kaynak": {ad: {"d": "yysk…", "n": {sıra: [başarılı, başarısız]}}}, "ilk": kaydın başladığı saat}."""
    h1 = int((simdi or time.time()) // 3600)
    h0 = h1 - saatler + 1
    x: Dict[str, Dict[int, tuple]] = {}
    for s, h, a, e in mdb.tuples("SELECT src,h,ok,err FROM health_h WHERE h BETWEEN ? AND ?", h0, h1):
        x.setdefault(s, {})[h - h0] = (a, e)
    prog = x.pop("", {})
    acik = [prog.get(i, (0, 0))[0] > 0 or any(i in q for q in x.values()) for i in range(saatler)]
    net = [prog.get(i, (0, 0))[1] if not any(q.get(i, (0, 0))[0] for q in x.values()) else 0 for i in range(saatler)]          # o saatte bir kaynak bile yanıt verdiyse kesinti saati sayılmaz
    serit = lambda q: "".join(saatlik(*q.get(i, (0, 0)), acik[i], net[i]) for i in range(saatler))
    return {"bas": h0, "acik": "".join("n" if net[i] else "y" if acik[i] else "k" for i in range(saatler)), "bos": serit({}), "kaynak": {s: {"d": serit(q), "n": q} for s, q in x.items()}, "ilk": mdb.val("SELECT MIN(h) FROM health_h")}


def _topla() -> dict:
    t0 = time.time()
    b = Depo()
    o = ortam(b)
    satir = [_satir(s, b, o) for s in list(KATALOG) + oteki()]
    borsalar = borsa_satirlari(b, o)
    x = [q for q in borsalar if q["id"] != "TR" and q["gun"] and not q.get("kapali")]
    next(r for r in satir if r["id"] == "borsalar")["veri"] = f"{len(x)} borsadan {sum(q['renk'] == YESIL for q in x)} tanesi güncel" if x else ""
    h = hukum(satir, borsalar, o)
    return {"t": o.simdi, "ref": o.t, "mod": o.mod, "bas": o.bas or None, "hukum": h, "satir": satir, "borsa": borsalar, "ms": round((time.time() - t0) * 1000)}


def bak(yas: float = 4.0) -> dict:
    """Bütün ışıklar. Aynı anda birkaç pencere sorar; sonuç birkaç saniye saklanır."""
    with _kilit:
        x = _depo.get("bak")
        if not x or x[0] != str(mdb.path) or not 0 <= time.time() - x[1] < yas or x[1] <= health.changed:
            x = _depo["bak"] = (str(mdb.path), time.time(), _topla())
        return x[2]


_son: Dict[str, dict] = {}               # depo → üst ışığın son hali


def saat_yanlis() -> str:
    """Bilgisayarın saati yanlışsa ne yapılacağı, doğruysa boş. Eldeki en yeni bülten bugünden ileri bir günün olamaz; ileri giden saati kaynakların yanıtındaki an gösterir."""
    d, t, k = mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'", default=0) or 0, cal.today(), saat_farki()
    if d > t:
        neden = f"Bilgisayarın tarihi {tr.day(t)} görünüyor, oysa {tr.day(d)} gününün bülteni burada."
    elif k:
        s = abs(k)
        neden = f"Bilgisayarın saati yaklaşık {f'{s / 86400:.0f} gün' if s > 1.5 * 86400 else f'{s / 3600:.0f} saat' if s > 5400 else 'bir saat' if s > 2700 else 'yarım saat' if s > 1200 else 'çeyrek saat'} {'geri' if k > 0 else 'ileri'}."
    else:
        return ""
    return neden + " Tarih ve saati düzelt: saat yanlışken veri yanlış güne yazılabilir, kaynaklara bağlanılamayabilir."


def ozet() -> Optional[dict]:
    """Üst çubuktaki ışık. Baştan hesap (dünya borsalarının sayımı) isteği bekletmesin diye arkada yapılır; o bitene dek son hali, hiç yoksa None döner."""
    x, k = _depo.get("bak"), str(mdb.path)
    if x and x[0] == k:
        h = bak(4.0)["hukum"]
        _son[k] = {"renk": h["renk"], "baslik": h["baslik"], "n": h["n"], "sorun": h["say"][KIRMIZI] + h["say"][SARI] + h["say"]["uyari"]}
    elif _kilit.acquire(blocking=False):
        _kilit.release()
        threading.Thread(target=_ilk, name="durum", daemon=True).start()
    return _son.get(k)


def _ilk() -> None:
    from ..core import bus
    try:
        bak()
        bus.publish("health", {"durum": True})
    except sqlite3.Error as e:
        log.info("Durum hesaplanamadı: %s", e)


# --- şimdi dene --------------------------------------------------------------------------------------------------------------
DENE: Dict[str, Tuple[Callable, bool]] = {}           # satır → (küçük sınama isteği, satırın bütün verisini yeniler mi); fn/durum.py doldurur
