"""Ekran blokları. Fonksiyonlar HTML değil bu blokları döndürür; tarayıcıda tek çizici hepsini aynı biçimde gösterir.

Biçim kodları (f): px fiyat · n0..n4 sayı · int adet · big 12,3 mr · pct işaretli renkli yüzde · pc sade yüzde · chg işaretli renkli sayı
x çarpan · bp baz puan · pp puan · date gün · dt gün saat · time saat · ym ay · y yıl · days gün sayısı · sym sembol bağlantısı · str metin · spark mini çizgi · bar hücre çubuğu · yn evet/hayır

Hücre düz değer ya da {v: değer, n: açıklama (üzerine gelince), c: ton, cmd: komut, sym: sembol, url: dış bağlantı}.
Ton (c): up down warn mute hot. Boş hücre None'dır, ekranda "–" olur; nedeni n ile verilir.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import tr


def col(id: str, label: str, f: str = "str", **kw) -> dict:
    """kw: tip (başlık açıklaması), csv (False: dosyaya yazılmaz), w (en), heat (True: sütun içi renk), al ('l'|'r'), dec, nm (True: dar ekranda gizli; "Bütün sütunlar" düğmesi açar), nt (True: işareti kazanç ya da kayıp demek değil, renksiz yazılır),
    top (yan yana sütunların ortak üst başlığı: "Getiri" altında 1 ay, 3 ay, 1 yıl)"""
    return dict({"id": id, "label": label, "f": f}, **kw)


def table(title: str, cols: List[dict], rows: List[dict], **kw) -> dict:
    """kw: sort (id, -1|1), limit, group (sütun), foot (satır), empty, search, note, id, dense, cmd (satır komutu şablonu: '{code} DES'), rowid. Satırda _pin: süzülse de sınırı aşsa da görünür"""
    return dict({"t": "table", "title": title, "cols": [c for c in cols if c], "rows": rows}, **kw)


def kv(title: str, items: Iterable[Optional[tuple]], cols: int = 3, **kw) -> dict:
    """items: (ad, değer, biçim[, açıklama[, ton[, komut]]])"""
    out = []
    for x in items:
        if x is None:
            continue
        d: Dict[str, Any] = {"k": x[0], "v": x[1], "f": x[2] if len(x) > 2 else "str"}
        for i, n in ((3, "n"), (4, "c"), (5, "cmd")):
            if len(x) > i and x[i]:
                d[n] = x[i]
        out.append(d)
    return dict({"t": "kv", "title": title, "cols": cols, "items": out}, **kw)


def tiles(items: Iterable[Optional[tuple]], **kw) -> dict:
    """Öne çıkan sayılar: (ad, değer, biçim, alt değer, alt biçim[, açıklama[, komut]]). kw: note"""
    out = []
    for x in items:
        if x:
            x = tuple(x) + (None,) * (7 - len(x))
            out.append({"k": x[0], "v": x[1], "f": x[2] or "str", "s": x[3], "sf": x[4] or "str", "n": x[5], "cmd": x[6]})
    return dict({"t": "tiles", "items": out}, **kw)


def series(name: str, d: Sequence, v: Sequence, **kw) -> dict:
    """kw: kind line|area|step|hist, color (1-8 | up | down | mute | hot | sign), f, w, dash, id, fc (gerçekleşen son gün: sonrası tahmindir, kesik çizilir), olc (line'daki gibi, yalnız bu seri)"""
    return dict({"name": name, "d": list(d), "v": list(v)}, **kw)


def line(title: str, ss: List[dict], f: str = "n2", **kw) -> dict:
    """Zaman serisi. kw: h, refs [(değer, ad)], marks [(gün, ad, ton)], imler [(gün, değer, "up"|"down", ad, büyüklük 0-1)] çizginin yanında ok, log, zero, base (True: başlangıç=100 yapılabilir), note, range (açılışta görünen gün), ranges (False: aralık düğmesi yok)
    olc: sürükleyerek ölçünce ne yazacağı, "yuzde" | "fark" | "puan" | "toplam" | "ort"; verilmezse biçimden anlaşılır (web/js/ui/olcer.js tur). tam: bu günden sonra her seansın noktası var, seans sayılabilir
    donem: görünen aralığın değişimi başlıkta (tek serili fiyatta kendiliğinden). kiyas {n, d, v}: başlıkta ve ölçüde yanına yazılan endeks. olay: _olay.blok
    gizli: True ise kaydedilen resimde tutar yerine yüzde yazar. kaynak: resimde yazan kaynak; verilmezse ekranın kaynakları. birim: resmin başlığında yazan para"""
    return dict({"t": "line", "title": title, "series": [s for s in ss if s["d"]], "f": f}, **kw)


def kopuk(d: Sequence, v: Sequence, gun: int = 20, son: int = 0) -> tuple:
    """Hesaplanamayan günleri hiç gelmeyen seride (zarar yılında F/K) aradaki boşluğu çizgi atlayıp birleştirmesin.
    son: grafiğin uzanacağı gün; seri daha önce bitiyorsa bitişi bugün sanılmaz."""
    if son and d and son > d[-1]:
        d, v = [*d, son], [*v, None]
    dd, vv = list(d[:1]), list(v[:1])
    for a, b, x in zip(d, d[1:], v[1:]):
        if (tr.to_date(b) - tr.to_date(a)).days > gun:
            dd.append(tr.ymd(tr.to_date(a) + dt.timedelta(days=1)))
            vv.append(None)
        dd.append(b)
        vv.append(x)
    return dd, vv


def bars(title: str, cats: Sequence, ss: List[dict], f: str = "n2", **kw) -> dict:
    """ss: [{name, v, color}]. kw: stack, horiz, sign (işarete göre renk), labels, h, cmds, refs, hot (ekrandaki şirketin sırası; o çubuk ayrı renkte)"""
    return dict({"t": "bars", "title": title, "cats": list(cats), "series": ss, "f": f}, **kw)


def scatter(title: str, pts: List[dict], x: tuple, y: tuple, **kw) -> dict:
    """pts: {x, y, l, sym (tıklayınca DES) ya da cmd, r, g, n}. x, y: (ad, biçim[, referans]). kw: line (a, b), h, groups [adlar], curve [(x, y)], lx ly (logaritmik eksen), quads: dört bölgenin (adı, rengi), sağ üstten saat yönünde"""
    ax = lambda q: {"label": q[0], "f": q[1], "ref": q[2] if len(q) > 2 else None}
    return dict({"t": "scatter", "title": title, "pts": pts, "x": ax(x), "y": ax(y)}, **kw)


def heat(title: str, rows: Sequence, cols: Sequence, v: List[list], f: str = "n2", **kw) -> dict:
    """rows, cols: yazı ya da {v, n (üzerine gelince açıklama), sym (komutta yazının yerine geçer), cmd}. kw: lo, hi, scale ('div'|'seq'), cmd ('{r} {c} CORR'), note"""
    return dict({"t": "heat", "title": title, "rows": list(rows), "cols": list(cols), "v": v, "f": f}, **kw)


def tree(title: str, items: List[dict], **kw) -> dict:
    """items: {l, sym, w (alan), c (renk değeri), g (grup), s (alt yazı), n, cmd (tıklayınca; yoksa sym DES)}. kw: lo, hi, f, h, cl (rengin adı), wl (alanın adı; boşsa alanlar eşit)"""
    return dict({"t": "tree", "title": title, "items": items}, **kw)


class Parca(list):
    """Komutlara bölünmüş metin. src: bölünmeden önceki hali; çeviri bütün cümleyle yapılır, komutlar sonra yerine konur."""
    src = ""

    @classmethod
    def of(cls, xs: Iterable, src: str) -> "Parca":
        p = cls(xs)
        p.src = src
        return p


def note(text: Any, tone: str = "info", title: str = "") -> dict:
    """text: metin ya da tıklanabilir komut taşıyan parça listesi (defs'teki gibi). {"url", "l"}: dışarı açılan bağlantı"""
    return {"t": "note", "text": text, "tone": tone, "title": title}


def yorum(text: Any, tone: str = "info", title: str = "") -> Optional[dict]:
    """Sayılardan çıkarılan yargı cümlesi ("ucuz", "güvende", "işe yarıyor"). Kullanıcı AYAR'dan açmadıkça yazılmaz: ekran yalnız veriyi gösterir."""
    from ..core import settings
    return note(text, tone, title) if settings.get("yorum") else None


def doc(f: Any) -> str:
    """Ekranın kendi açıklaması (docstring) not metni olarak: her satır bir paragraf"""
    return "\n".join(" ".join(x.split()) for x in (f.__doc__ or "").splitlines() if x.strip())


def text(title: str, body: str, **kw) -> dict:
    """kw: note, cut (bu kadar harften uzunsa kısaltılır, düğmeyle açılır), lang (yazı Türkçe değilse: "en")"""
    return dict({"t": "text", "title": title, "body": body}, **kw)


def items(title: str, xs: List[dict], **kw) -> dict:
    """Haber ve bildirim listesi: {ts, title, text, tag, src, cmd, url, sym, c}. own: başlıkları program yazdı, kaynaktan gelmedi; o zaman onlar da çevrilir"""
    return dict({"t": "items", "title": title, "items": xs}, **kw)


def defs(title: str, items: List[dict], **kw) -> dict:
    """Açıklama listesi: {k ad, v metin, cmd komut, l komutun görünen yazımı, to ada tıklayınca açılan komut, kb ad bir tuş mu, c adın tonu}. Metin parça listesi de olabilir: ["Ayrıntısı ", {"cmd": "SEKT", "l": "SEKT"}, " ekranında."]
    kw: look ('' ad–metin–komut | 'ask' soru–komut–metin | 'kod' komut–ad–metin | 'cmd' komut–metin), sub"""
    return dict({"t": "defs", "title": title, "items": [{k: v for k, v in x.items() if v} for x in items]}, **kw)


def form(action: str, fields: List[dict], submit: str, title: str = "", **kw) -> dict:
    """fields: {id, label, type text|num|date|select|check|area|sym, value, options, hint, w}. kw: quiet (ikincil düğme: vazgeçme gibi asıl iş olmayan), off (True: gönderilecek bir şey yok, düğme kapalı)"""
    return dict({"t": "form", "action": action, "fields": fields, "submit": submit, "title": title}, **kw)


def row(*blocks: dict, w: Optional[Sequence[float]] = None) -> dict:
    """Yan yana bloklar; dar ekranda alt alta iner. Liste verilirse o sütunda alt alta dizilir."""
    bs = [{"t": "stack", "blocks": [x for x in b if x]} if isinstance(b, (list, tuple)) else b for b in blocks if b]
    return {"t": "row", "blocks": bs, "w": list(w) if w else [1] * len(bs)}


def custom(mod: str, data: dict) -> dict:
    """web/js/panels/<mod>.js ile çizilen özel ekran."""
    return {"t": "custom", "mod": mod, "data": data}


def cell(v, n: str = "", c: str = "", **kw):
    """Açıklamalı ya da tonlu hücre. tel: telefonda onun yerine yazılan kısa ad."""
    d = {"v": v}
    if n:
        d["n"] = n
    if c:
        d["c"] = c
    d.update({k: x for k, x in kw.items() if x})
    return d if len(d) > 1 else v


def link(code: str, sym: str = "", label: str = "") -> dict:
    return {"v": label or code, "sym": sym or code}


def thin(d: Sequence, v: Sequence, n: int = 1500) -> Tuple[list, list]:
    """Uzun seriyi ekran için seyreltir; ilk, son ve her aralığın uçları kalır."""
    if len(d) <= n:
        return list(d), list(v)
    k = len(d) / (n / 2)
    keep = {0, len(d) - 1}
    i = 0.0
    while i < len(d):
        a, b = int(i), min(len(d), int(i + k))
        q = [j for j in range(a, b) if v[j] is not None]
        if q:
            keep.add(min(q, key=lambda j: v[j]))
            keep.add(max(q, key=lambda j: v[j]))
        i += k
    ix = sorted(keep)
    return [d[j] for j in ix], [v[j] for j in ix]
