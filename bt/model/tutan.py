"""Hisseyi hangi fonlar tutuyor: KAP'ın fon portföy raporlarından sahiplik, ortalama maliyet ve aydan aya değişim.

Yatırım fonları her ayın portföyünü, herkese satılmayan serbest fonlar her haftanınkini KAP'a yazar; emeklilik fonlarının hisse dökümü KAP'ta yoktur.
Raporları `jobs/fonrapor.py` indirir. Burada okunan raporun sınanması, hisse ve fon yönünden toplamlar ve ekran cümleleri vardır.
Aydan aya değişim yalnız iki ayı da okunmuş fonlarla hesaplanır: bu ay ilk kez okunan fonun eski hisseleri alım sayılmaz. Bedelsizden önceki
adetler ve maliyetler bugünkü pay sayısına çevrilir.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from . import ca, fund, inst, kapx, quotes

SUM_TOL = 0.5               # satırların toplamı ile raporun basılı ara toplamı arasındaki en büyük fark, %
SIZE_TOL = 2.0              # raporun toplam değeri ile TEFAS'taki fon büyüklüğü arasındaki en büyük fark, %
HS_TOL = 1.0                # portföydeki hisse payı ile TEFAS'ın aynı güne ait hisse yüzdesi arasındaki en büyük fark, puan
HS_LAG = 12.0               # aynı günün dağılımı yoksa bir gün eskisiyle, ya da raporda portföy değeri okunamadıysa toplam değerle kıyasta
PX_TOL = 0.6                # rapordaki fiyat ile o günün kapanışı arasındaki en büyük fark, %
CRUMB = 0.001               # fonun değerinde payı bunun (%) altında kalan artık, sahiplik sayılmaz: satıştan geriye kalan bir iki lot
MOST = 225                  # ayda en çok bu kadar rapor okunur, hissesi en çok olan fondan başlayarak: raporu olan fonların hissesinin %96'sı
MOVED = 2.0                 # pay sayısı iki rapor arasında bu katı aşan fon (devir, birleşme) aydan aya değişime katılmaz
SEEN = 0.5                  # hisseyi tutan fonların elindeki payın en az bu kadarının önceki ayı da biliniyorsa değişim yüzdeyle ve cümleyle anlatılır
STILL = 0.5                 # net değişim ellerindekinin bu yüzdesinden azsa "neredeyse değişmedi"
_SKIP = ("odunc", "opsiyon", "viop", "turev", "futures", "teminat", "varant", "ruchan")

_ready = False
_mem: Dict[Any, tuple] = {}
_lock = threading.Lock()


def tables() -> None:
    global _ready
    if _ready:
        return
    mdb.ex("""CREATE TABLE IF NOT EXISTS pdr(code TEXT NOT NULL, ym INTEGER NOT NULL, idx INTEGER, ts TEXT, wk INTEGER, d INTEGER, total REAL, port REAL, w REAL, hs REAL, n INTEGER,
        state TEXT, why TEXT, at REAL, PRIMARY KEY(code, ym)) WITHOUT ROWID""")
    if "port" not in [c[1] for c in mdb.tuples("PRAGMA table_info(pdr)")]:       # ilk hâlinde bu sütun yoktu
        mdb.ex("ALTER TABLE pdr ADD COLUMN port REAL")
    mdb.ex("CREATE TABLE IF NOT EXISTS pdr_h(ym INTEGER NOT NULL, sym TEXT NOT NULL, code TEXT NOT NULL, lots REAL, cost REAL, px REAL, val REAL, w REAL, PRIMARY KEY(ym, sym, code)) WITHOUT ROWID")
    mdb.ex("CREATE INDEX IF NOT EXISTS pdr_h_fon ON pdr_h(ym, code)")
    _ready = True


def reset() -> None:
    """Depo değişince (testler)."""
    global _ready
    _ready = False
    _mem.clear()


# --- okunan raporun sınanması --------------------------------------------------------------------------------
def symbol(code: str, sfx: str = "") -> Optional[str]:
    """Rapordaki kod Borsa İstanbul'da işlem gören bir hisse mi? Borsa fonu (.F) ve gayrimenkul sertifikası (.G) değildir."""
    return code if sfx in ("", "E") and inst.iid("EQ:" + code) else None


def digest(rows: Iterable[dict], known: Callable[[str, str], Optional[str]] = symbol) -> Dict[str, list]:
    """Rapordaki satırlar hisse başına toplanır: {kod: [adet, ortalama maliyet, fiyat, değer, ağırlık]}. Alış alış yazılan raporda maliyet adetle
    ağırlıklıdır; satılmış ama takası bitmemiş paylar eksi satırdır ve düşülür. Ödünç verilenler ayrıca listelenir, ana satırda zaten vardır."""
    out: Dict[str, list] = {}
    paid: Dict[str, List[float]] = defaultdict(lambda: [0.0, 0.0])
    for q in rows:
        s = known(q["code"], q["sfx"])
        if not s or not q["val"] or not q["n"] or any(k in tr.fold(q["grp"]) for k in _SKIP):
            continue
        r = out.setdefault(s, [0.0, None, None, 0.0, 0.0])
        r[0] += q["n"]
        r[3] += q["val"]
        r[4] += q["w"] or 0.0
        r[2] = q["px"] or r[2]
        if q["cost"] and q["n"] > 0:
            paid[s][0] += q["n"] * q["cost"]
            paid[s][1] += q["n"]
    for s, r in out.items():
        a, b = paid[s]
        r[1] = a / b if b and r[2] and 0.005 < a / b / r[2] < 200 else None
    return {s: r for s, r in out.items() if r[0] >= 1 and r[3] > 0}


def day_of(H: Dict[str, list], closes: Callable[[int], Dict[str, float]], days: Sequence[int]) -> Tuple[int, float]:
    """Raporun değerleme günü: fiyatları hangi günün kapanışıyla tutuyor? Dönen (gün, tutan değerin payı); günler tercih sırasıyla verilir."""
    best = (0, 0.0)
    for d in days:
        c = closes(d)
        t = sum(r[3] for s, r in H.items() if s in c)
        hit = sum(r[3] for s, r in H.items() if s in c and r[2] and abs(r[2] / c[s] - 1) * 100 <= PX_TOL)
        if t and hit / t > best[1] + 0.02:
            best = (d, hit / t)
        if best[1] >= 0.97:
            break
    return best


def judge(R: Dict[str, Any], days: Sequence[int], closes: Callable[[int], Dict[str, float]], size: Callable[[int], Optional[float]],
          share: Callable[[int], Tuple[Optional[float], bool]], known: Callable[[str, str], Optional[str]] = symbol) -> Dict[str, Any]:
    """Okunan raporu dört yoldan sınar: basılı ara toplam, o günün kapanışları, TEFAS'taki büyüklük ve hisse yüzdesi. Tutmayan rapor kullanılmaz.
    days: olası değerleme günleri; size(d) ve share(d): TEFAS'ın o günün kapanışına karşılık gelen büyüklüğü ve (hisse yüzdesi, aynı gün mü)."""
    H = digest(R["rows"], known)
    out = {"state": "red", "why": "", "d": days[0] if days else 0, "H": H, "w": None, "hs": None, "total": R["total"], "port": R.get("port")}
    if not R["rows"]:
        return dict(out, why="Hisse tablosu okunamadı; taranmış (resim) belge olabilir")
    for i, j, printed, mine in R["sums"]:
        if any(known(q["code"], q["sfx"]) for q in R["rows"][i:j]) and abs(mine / printed - 1) * 100 > SUM_TOL:
            return dict(out, why=f"Satırların toplamı raporun ara toplamından %{tr.fmt(abs(mine / printed - 1) * 100, 1)} farklı")
    if H:                                                       # hissesi olmayan fonda değerleme günü fiyatlardan bulunamaz: beklenen gün kalır
        out["d"], hit = day_of(H, closes, days)
        if hit < 0.9:
            return dict(out, why=f"Fiyatların yalnız %{tr.fmt(hit * 100, 0)}'i borsanın kapanışlarıyla tutuyor" if hit else "Fiyatlar borsanın kapanışlarıyla tutmuyor")
    z = size(out["d"])
    if H and z and R["total"] and abs(R["total"] / z - 1) * 100 > SIZE_TOL:
        return dict(out, why=f"Fonun büyüklüğü raporda {tr.big(R['total'])}, TEFAS'ta {tr.big(z)} TL")
    base = R["total"] or z
    if not base:
        return dict(out, why="Fonun toplam değeri bulunamadı")
    val, top = sum(r[3] for r in H.values()), out["port"] or base          # TEFAS yüzdeleri, borçlar düşülmeden önceki portföye böler
    out["total"], out["w"] = base, 100 * val / base
    for r in H.values():
        r[4] = 100 * r[3] / base                                # basılı yüzde iki ondalıktır; küçük pay sıfır görünmesin
    out["H"] = {k: r for k, r in H.items() if r[4] >= CRUMB}
    h, same = share(out["d"])
    out["hs"] = h
    p = [100 * v / top for v in (val, val + _etfs(R["rows"], known))]
    if h is not None and min(abs(x - h) for x in p) > (HS_TOL if same and out["port"] else HS_LAG):
        return dict(out, why=f"Hisse ağırlığı raporda %{tr.fmt(p[0], 1)}, TEFAS'ta %{tr.fmt(h, 1)}")
    return dict(out, state="ok")


def _etfs(rows: Iterable[dict], known: Callable[[str, str], Optional[str]]) -> float:
    """Raporda hisseler arasında yazılan borsa fonlarının (GMSTR…) değeri: TEFAS onları da hisse sayabiliyor."""
    return sum(q["val"] for q in rows if q["val"] and not known(q["code"], q["sfx"]) and (q["sfx"] == "F" or inst.iid("ETF:" + q["code"])) and not any(k in tr.fold(q["grp"]) for k in _SKIP))


def store(code: str, ym: int, rec: dict, J: Dict[str, Any]) -> None:
    """Sınanmış raporu yazar; aynı ayın eski kaydının yerine geçer. Tutmayan raporun yalnız künyesi ve nedeni kalır."""
    tables()
    ok = J["state"] == "ok"
    with mdb.tx():                                              # künye ile döküm birlikte yazılır: yarıda kalan kayıt ekranı bozmasın
        mdb.ex("DELETE FROM pdr_h WHERE ym=? AND code=?", ym, code)
        if ok:
            mdb.many("INSERT OR REPLACE INTO pdr_h(ym,sym,code,lots,cost,px,val,w) VALUES(?,?,?,?,?,?,?,?)", [(ym, s, code, *r) for s, r in J["H"].items()])
        mdb.ex("INSERT OR REPLACE INTO pdr(code,ym,idx,ts,wk,d,total,port,w,hs,n,state,why,at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", code, ym, rec["idx"], rec["ts"], rec.get("week") or 0,
               J["d"], J["total"], J.get("port"), J["w"], J["hs"], len(J["H"]) if ok else 0, J["state"], J["why"], time.time())
    _mem.pop(ym, None)


# --- aylar ---------------------------------------------------------------------------------------------------
class Month:
    """Bir ayın okunmuş raporları. F: {fon: künye}, H: {hisse: {fon: (adet, maliyet, fiyat, değer, ağırlık)}}, bad: okunamayan ya da tutmayan raporlar."""
    def __init__(self, ym: int):
        self.ym = ym
        rs = mdb.rows("SELECT * FROM pdr WHERE ym=?", ym)
        self.F = {r["code"]: r for r in rs if r["state"] == "ok"}
        self.bad = [r for r in rs if r["state"] != "ok"]
        self.H: Dict[str, Dict[str, tuple]] = defaultdict(dict)
        self.P: Dict[str, Dict[str, tuple]] = defaultdict(dict)
        for s, k, *v in mdb.tuples("SELECT sym,code,lots,cost,px,val,w FROM pdr_h WHERE ym=?", ym):
            if k in self.F:                                     # iki sorgu arasında yazılan rapor bir sonraki okumada girer
                self.H[s][k] = self.P[k][s] = tuple(v)
        self.val = sum(v[3] for h in self.H.values() for v in h.values())


def in_port(m: dict) -> float:
    """Hissenin fon portföyündeki payı, %: TEFAS'ın yüzdesiyle aynı taban (borçlar düşülmemiş). Portföy değeri okunamamışsa toplam değere göre."""
    w = m["w"] or 0.0
    return w * m["total"] / m["port"] if m["port"] and m["total"] else w


def month(ym: int) -> Month:
    tables()
    tag = tuple(mdb.tuples("SELECT COUNT(*),MAX(at) FROM pdr WHERE ym=?", ym)[0])
    with _lock:
        m = _mem.get(ym)
        if not m or m[0] != tag:
            m = _mem[ym] = (tag, Month(ym))
        return m[1]


def stamp() -> tuple:
    """Okunan raporların imzası; hesap saklayan bununla eskidiğini anlar."""
    tables()
    return tuple(mdb.tuples("SELECT COUNT(*),MAX(at) FROM pdr")[0])


def shown() -> Tuple[int, int]:
    """Ekranda gösterilen ay ve kıyaslandığı önceki ay (yoksa 0). Yeni ay, bir öncekinin değerinin %60'ı kadar rapor okununca öne geçer."""
    tables()
    v = {ym: x or 0 for ym, x in mdb.tuples("SELECT ym,SUM(total*w/100) FROM pdr WHERE state='ok' GROUP BY ym")}
    ms = sorted(v, reverse=True)
    if not ms:
        return 0, 0
    a = next((m for i, m in enumerate(ms) if i + 1 == len(ms) or v[m] >= 0.6 * v[ms[i + 1]]), ms[0])
    b = before(a)
    return a, b if b in v else 0


def before(ym: int) -> int:
    return ym - 1 if ym % 100 > 1 else ym - 89


# --- fon ve pay bilgisi --------------------------------------------------------------------------------------
def is_index(name: str) -> bool:
    """Endeksi izleyen fon: alımı yöneticinin görüşü değil, fona giren paradır."""
    return "endeksi" in tr.fold(name)


def worth(ym: int) -> Dict[str, float]:
    """Bütün fonların elindeki hisse, TL: ay sonundaki büyüklük × TEFAS'ın hisse yüzdesi. Raporların okunma sırası ve ekrandaki kapsama oranı buradan."""
    d = mdb.val("SELECT MAX(d) FROM fund_a WHERE d BETWEEN ? AND ?", ym * 100 + 1, ym * 100 + 31)
    if not d:
        return {}
    size = {k: p * n for k, p, n in mdb.tuples("SELECT code,px,shares FROM fund_d WHERE d=?", d) if p and n}
    hs = ((k, json.loads(x).get("hs") or 0) for k, x in mdb.tuples("SELECT code,data FROM fund_a WHERE d=?", d) if k in size)
    return {k: size[k] * h / 100 for k, h in hs if h > 0}


def exchange_codes() -> Dict[str, str]:
    """Borsa fonları KAP'ta borsa koduyla yazılır (ZPLIB), TEFAS'ta fon koduyla (ZBP)."""
    b = fund.board()
    return {x["etf"]: k for k, x in (b or {}).get("f", {}).items() if x.get("etf")}


def bonus(sym: str, d0: int, d1: int) -> float:
    """d0'dan sonra d1'e dek yapılan bedelsizlerle bir payın kaç pay olduğu. Bedelli alım sayılır, çarpan değildir."""
    k = 1.0
    for e in ca.events(sym):
        if e["bonus"] and d0 < e["d"] <= d1:
            k *= 1 + e["bonus"]
    return k


def frees() -> Dict[str, float]:
    """Fiili dolaşımdaki pay sayıları (KAP); saatte bir yeniden okunur."""
    x = _mem.get("free")
    if not x or time.time() - x[0] > 3600:
        t = kapx.table_of("dolasim")[0]
        x = _mem["free"] = (time.time(), {q[0]: q[6] for rs in t.values() for q in rs if q[6]})
    return x[1]


def quote(sym: str) -> Tuple[Optional[float], Optional[float]]:
    """Tek hissenin (fiyatı, fiili dolaşımdaki pay sayısı). Dolaşım KAP'tan, orada yoksa borsa bülteninden."""
    q = quotes.get("EQ:" + sym)
    return q.get("px"), frees().get(sym) or (q.get("extra") or {}).get("free_shares")


def part(lots: float, fr: Optional[float]) -> Optional[float]:
    """Dolaşımdaki paya oran, %. Yüzü aşıyorsa fonlardan biri dolaşımda sayılmayan büyük ortaktır (Ziraat'in fonundaki ZRGYO): oran anlamsızdır, None."""
    p = 100 * lots / fr if fr else None
    return p if p is not None and p <= 100 else None


def prices() -> Dict[str, Optional[float]]:
    return {k: q.get("px") for k, q in quotes.market().items()}


# --- iki ayın kıyası -----------------------------------------------------------------------------------------
class View:
    """Gösterilen ay (a), bir önceki (b) ve aralarındaki kıyasın kuralları.

    both: iki raporu da okunmuş fonlar, değişim yalnız bunlarla hesaplanır. moved: pay sayısı ay içinde iki katını aşan ya da yarının altına inen
    fonlar (devir, birleşme); hisseleri piyasadan alınmadığı için değişime katılmaz. ix: endeksi izleyen fonlar."""
    def __init__(self, a: Month, b: Optional[Month], names: Dict[str, str], today: int):
        self.a, self.b, self.today, self.names = a, b, today, names
        self.ix = {k for k in set(a.F) | set(b.F if b else ()) if is_index(names.get(k) or "")}
        both = set(a.F) & set(b.F) if b else set()
        self.moved = {k for k in both if not 1 / MOVED <= units(k, a.F[k]["d"]) / units(k, b.F[k]["d"]) <= MOVED} if b else set()
        self.both = both - self.moved
        self._k: Dict[Tuple[str, int], float] = {}
        self._all: Dict[str, List[dict]] = {}

    def k(self, sym: str, d: int) -> float:
        q = (sym, d)
        if q not in self._k:
            self._k[q] = bonus(sym, d, self.today)
        return self._k[q]


def units(code: str, d: int) -> float:
    """Fonun d gününün kapanışındaki pay sayısı (TEFAS ertesi iş gününün tarihiyle yazar); bilinmiyorsa 1."""
    return mdb.val("SELECT shares FROM fund_d WHERE code=? AND d>? ORDER BY d LIMIT 1", code, d) or 1.0


def view() -> Optional[View]:
    """Ekranda gösterilecek iki ay; hiç rapor okunmamışsa None. Yeni rapor okununca ya da gün değişince yeniden kurulur."""
    ym, prev = shown()
    if not ym:
        return None
    tag = (ym, prev, stamp(), cal.today())
    x = _mem.get("view")
    if not x or x[0] != tag:
        M = fund.meta()
        x = _mem["view"] = (tag, View(month(ym), month(prev) if prev else None, {k: v.get("name") or k for k, v in M.items()}, cal.today()))
    return x[1]


# --- hisse yönünden ------------------------------------------------------------------------------------------
def rows_of(sym: str, V: View) -> List[dict]:
    """Hisseyi tutan ve ay içinde bütünüyle satan fonlar. Adet ve maliyet bugünkü pay sayısına çevrilmiştir; chg yalnız iki ayı da bilinen fonda doludur."""
    H, P = V.a.H.get(sym, {}), V.b.H.get(sym, {}) if V.b else {}
    out = []
    for f in sorted(set(H) | (set(P) & V.both)):
        h, p, m = H.get(f), P.get(f), V.a.F[f]
        k = V.k(sym, m["d"])
        now, was = h[0] * k if h else 0.0, p[0] * V.k(sym, V.b.F[f]["d"]) if p and V.b else 0.0
        chg = now - was if f in V.both else None
        chg = 0.0 if chg is not None and abs(chg) < 1 else chg
        out.append({"f": f, "ix": f in V.ix, "lots": now, "val": h[3] if h else 0.0, "w": h[4] if h else 0.0, "cost": h[1] / k if h and h[1] else None, "px": h[2] / k if h and h[2] else None,
                    "d": m["d"], "was": was, "chg": chg, "tag": "" if chg is None else "yeni" if now and not was else "cikti" if was and not now else ""})
    return out


def total(R: Iterable[dict]) -> Dict[str, Any]:
    """rows_of() satırlarının toplamı. cost: maliyetini yazan fonların adetle ağırlıklı ortalaması, cl o fonların elindeki adet.
    kn: değişimi bilinen fon sayısı; seen: eldeki payın ne kadarının değişimi biliniyor (0-1)."""
    R = list(R)
    held, both = [r for r in R if r["lots"]], [r for r in R if r["chg"] is not None]
    paid = [r for r in held if r["cost"]]
    cl, lots = sum(r["lots"] for r in paid), sum(r["lots"] for r in held)
    return {"n": len(held), "lots": lots, "kn": len(both), "seen": sum(r["lots"] for r in both) / lots if lots else float(bool(both)), "val": sum(r["val"] for r in held), "net": sum(r["chg"] for r in both), "was": sum(r["was"] for r in both),
            "nb": sum(r["chg"] > 0 for r in both), "ns": sum(r["chg"] < 0 for r in both), "new": sum(r["tag"] == "yeni" for r in both), "gone": sum(r["tag"] == "cikti" for r in both),
            "cl": cl, "cn": len(paid), "cost": sum(r["lots"] * r["cost"] for r in paid) / cl if cl else None}


def holders(sym: str, kind: str = "") -> Optional[Dict[str, Any]]:
    """Hissenin fonlardaki durumu: total() + satırlar, ay, okunan fon sayısı, fiyat, dolaşım payı. kind: "" bütün fonlar, "y" yönetilenler,
    "e" endeksi izleyenler. y ve e: iki kümenin ayrı toplamı. Hiç rapor okunmamışsa None."""
    V = view()
    if not V:
        return None
    R = rows_of(sym, V)
    y, e = total(r for r in R if not r["ix"]), total(r for r in R if r["ix"])
    R = [r for r in R if not kind or r["ix"] == (kind == "e")]
    x = {**(y if kind == "y" else e if kind == "e" else total(R)), "sym": sym, "rows": R, "y": y, "e": e, "ym": V.a.ym, "prev": V.b.ym if V.b else 0}
    x["read"] = len([k for k in V.a.F if not kind or (k in V.ix) == (kind == "e")])
    px, fr = quote(sym)
    x.update(px=px, free=fr, share=part(x["lots"], fr), pl=100 * (px / x["cost"] - 1) if px and x["cost"] else None, moved=sorted(f for f in V.a.H.get(sym, {}) if f in V.moved))
    return x


def ranking(kind: str = "") -> Optional[List[dict]]:
    """Bütün hisseler, holders() ile aynı alanlar. flow: ay içindeki net alım, TL; fonların raporundaki ay sonu fiyatıyla."""
    V = view()
    if not V:
        return None
    if kind not in V._all:
        out = []
        for s in sorted(set(V.a.H) | set(V.b.H if V.b else ())):
            R = [r for r in rows_of(s, V) if not kind or r["ix"] == (kind == "e")]
            x = total(R)
            if x["n"] or x["gone"]:
                t = next((r["px"] for r in R if r["px"]), None) or next((h[2] / V.k(s, V.b.F[f]["d"]) for f, h in V.b.H.get(s, {}).items() if h[2]) if V.b else iter(()), None)
                out.append(dict(x, sym=s, end=t, flow=x["net"] * t if t and x["kn"] else None))
        V._all[kind] = out
    Q, out = prices(), []
    for x in V._all[kind]:
        px = Q.get(x["sym"])
        out.append(dict(x, px=px, pl=100 * (px / x["cost"] - 1) if px and x["cost"] else None))
    return out


# --- fon yönünden --------------------------------------------------------------------------------------------
def inside(code: str) -> Optional[Dict[str, Any]]:
    """Fonun içindeki hisseler, büyükten küçüğe; önceki ayla kıyaslı. Raporu okunmamışsa None."""
    V = view()
    if not V or code not in V.a.F:
        return None
    m, both = V.a.F[code], bool(V.b) and code in V.both
    P, Q = V.a.P.get(code, {}), V.b.P.get(code, {}) if both and V.b else {}
    rows = []
    for s in sorted(set(P) | set(Q)):
        h, p, k = P.get(s), Q.get(s), V.k(s, m["d"])
        now, was = h[0] * k if h else 0.0, p[0] * V.k(s, V.b.F[code]["d"]) if p and V.b else 0.0
        chg = now - was if both else None
        rows.append({"sym": s, "lots": now, "val": h[3] if h else 0.0, "w": h[4] if h else 0.0, "w0": (p[4] if p else 0.0) if both else None, "cost": h[1] / k if h and h[1] else None, "was": was,
                     "chg": 0.0 if chg is not None and abs(chg) < 1 else chg, "tag": ("yeni" if not was else "cikti" if not now else "") if both else ""})
    rows.sort(key=lambda r: (-r["w"], -(r["w0"] or 0)))
    return {"ym": V.a.ym, "prev": V.b.ym if both and V.b else 0, "d": m["d"], "wk": m["wk"], "w": m["w"] or 0.0, "w1": in_port(m), "total": m["total"], "idx": m["idx"], "moved": code in V.moved, "rows": rows}


def missing(code: str) -> Optional[dict]:
    """Fonun son raporu okunamadıysa künyesi ve nedeni."""
    tables()
    r = mdb.row("SELECT * FROM pdr WHERE code=? ORDER BY ym DESC LIMIT 1", code)
    return dict(r) if r and r["state"] != "ok" else None


def unread(code: str) -> Tuple[str, Optional[float]]:
    """Fonun dökümü neden yok? ("yok", yüzde): TEFAS'a göre Borsa İstanbul hissesi yok ya da çok az; ("kap", None): KAP'ta raporu yok;
    ("uzak", sıra): hissesi en çok olan MOST fon arasında değil; ("sira", None): okunmayı bekliyor."""
    a = mdb.val("SELECT data FROM fund_a WHERE code=? ORDER BY d DESC LIMIT 1", code)
    hs = json.loads(a).get("hs", 0.0) if a else None
    if hs is not None and hs < 1:
        return "yok", hs
    ym = shown()[0]
    c, X, w = cache.read(f"pdr:liste:{ym}"), exchange_codes(), worth(ym)
    L = {X.get(r["code"], r["code"]) for r in c[0]["rs"]} if c else set()
    if L and code not in L:
        return "kap", None
    n = 1 + sum(w.get(k, 0) > w.get(code, 0) for k in L)
    return ("uzak", n) if n > MOST else ("sira", None)


def overlap(x: Dict[str, tuple], y: Dict[str, tuple]) -> Tuple[float, List[str]]:
    """İki fonun hisse kısımlarının örtüşmesi, %: her hissede küçük olan payın toplamı. Paylar fonun hisse kısmına bölünür ki nakit oranı sonucu değiştirmesin."""
    a, b = sum(v[4] for v in x.values()), sum(v[4] for v in y.values())
    if not a or not b:
        return 0.0, []
    m = {s: min(x[s][4] / a, y[s][4] / b) for s in set(x) & set(y)}
    return 100 * sum(m.values()), sorted(m, key=lambda s: (-m[s], s))


def alike(code: str, n: int = 8) -> List[dict]:
    """Hisseleri en çok örtüşen öteki fonlar: {f, o (%), same (ortak hisse), top (en büyük ortaklar)}. Beşten az hissesi olan fon kıyaslanmaz."""
    V = view()
    x = V.a.P.get(code) if V else None
    if not x or not V or len(x) < 5:
        return []
    out = []
    for k, y in V.a.P.items():
        if k != code and len(y) >= 5:
            o, s = overlap(x, y)
            out.append({"f": k, "o": o, "same": len(s), "top": s[:3]})
    return sorted(out, key=lambda r: (-r["o"], r["f"]))[:n]


# --- cümle ---------------------------------------------------------------------------------------------------
def move(net: float, was: float) -> int:
    """Net değişimin yönü: 1 alım, -1 satım; ellerindekinin %0,5'inden azsa 0."""
    if not was:
        return 1 if net > 0 else 0
    r = 100 * net / was
    return 0 if abs(r) < STILL else 1 if r > 0 else -1


def say(x: Optional[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """Hissenin fonlardaki durumunu anlatan cümleler ve tonları. Eşikler: değişim ellerindekinin %0,5'inden azsa durağan, fiyat maliyetten %2'den az uzaksa başa baş."""
    if not x or not x["read"]:
        return []
    c, ay = x["sym"], tr.AYLAR[x["ym"] % 100 - 1]
    if not x["n"]:
        return [(f"{c} hissesini, {ay} raporu okunan {x['read']} fondan hiçbiri tutmuyor.", "mid")]
    q, tek = tr.big(x["lots"]), next((r["f"] for r in x.get("rows") or () if r["lots"]), "") if x["n"] == 1 else ""
    out = [(f"{c} hissesini, raporu okunan {x['read']} fondan yalnız {tek} tutuyor: {q} lot, borsada dolaşan payların %{tr.fmt(x['share'], 2 if x['share'] < 1 else 1)} kadarı." if x["share"] is not None
            else f"{c} hissesini, raporu okunan {x['read']} fondan yalnız {tek} tutuyor: {q} lot.", "mid")] if tek else \
          [(f"{c} hissesini {x['n']} fon tutuyor (raporu okunan {x['read']} fon içinde); ellerindeki {q} lot, borsada dolaşan payların %{tr.fmt(x['share'], 2 if x['share'] < 1 else 1)} kadarı." if x["share"] is not None
            else f"{c} hissesini {x['n']} fon tutuyor (raporu okunan {x['read']} fon içinde); ellerinde {q} lot var.", "mid")]
    if x["prev"] and x["seen"] >= SEEN and x["was"] + x["net"] > 0:
        k, v = move(x["net"], x["was"]), tr.big(abs(x["net"]))
        r = tr.fmt(100 * abs(x["net"]) / x["was"], 1) if x["was"] else ""
        y, e = x["y"], x["e"]
        i, j = move(y["net"], y["was"]), move(e["net"], e["was"])
        if i and i != k and e["n"] and y["was"] and y["seen"] >= SEEN:   # toplamı endeks fonları belirliyor: hisseyi seçerek alanların yaptığı ayrıca söylenir
            v, z, r = tr.big(abs(y["net"])), tr.big(abs(e["net"])), tr.fmt(100 * abs(y["net"]) / y["was"], 1)
            out.append((f"{ay} ayında yönetilen fonlar net {v} lot aldı, endeksi izleyen fonlar {z} lot sattı.", "good") if j < 0 else
                       (f"{ay} ayında yönetilen fonlar net {v} lot sattı, endeksi izleyen fonlar {z} lot aldı.", "bad") if j > 0 else
                       (f"{ay} ayında yönetilen fonlar net {v} lot aldı, ellerindeki pay %{r} arttı; endeksi izleyen fonlarınki neredeyse değişmedi.", "good") if i > 0 else
                       (f"{ay} ayında yönetilen fonlar net {v} lot sattı, ellerindeki pay %{r} azaldı; endeksi izleyen fonlarınki neredeyse değişmedi.", "bad"))
        elif not k:
            out.append((f"{ay} ayında fonların elindeki pay neredeyse değişmedi.", "mid"))
        elif not r:
            out.append((f"{ay} ayında fonlar net {v} lot aldı; bir ay önce ellerinde yoktu.", "good"))
        else:
            out.append((f"{ay} ayında fonlar net {v} lot aldı; ellerindeki pay %{r} arttı.", "good") if k > 0 else (f"{ay} ayında fonlar net {v} lot sattı; ellerindeki pay %{r} azaldı.", "bad"))
    if x["pl"] is not None and x["cl"] >= 0.3 * x["lots"]:
        m, p, k = tr.fmt(x["cost"], 2), tr.fmt(x["px"], 2), tr.fmt(abs(x["pl"]), 1)
        out.append((f"Ortalama maliyeti {m} TL, fiyat {p} TL: başa başa yakın.", "mid") if tek and abs(x["pl"]) < 2 else
                   (f"Ortalama maliyeti {m} TL, fiyat {p} TL: %{k} kârda.", "good") if tek and x["pl"] > 0 else
                   (f"Ortalama maliyeti {m} TL, fiyat {p} TL: %{k} zararda.", "bad") if tek else
                   (f"Ortalama maliyetleri {m} TL, fiyat {p} TL: başa başa yakınlar.", "mid") if abs(x["pl"]) < 2 else
                   (f"Ortalama maliyetleri {m} TL, fiyat {p} TL: ortalamada %{k} kârdalar.", "good") if x["pl"] > 0 else
                   (f"Ortalama maliyetleri {m} TL, fiyat {p} TL: ortalamada %{k} zarardalar.", "bad"))
    return out


def ozet(r: Optional[dict]) -> List[dict]:
    """`sahip.ozet` sözleşmesi için fonların payı: [{s, ton, cmd}]. BIST hissesi değilse ya da rapor okunmamışsa boş."""
    if not r or r.get("kind") != "EQ":
        return []
    return [{"s": s, "ton": t, "cmd": f"{r['code']} TUTAN"} for s, t in say(holders(r["code"]))]
