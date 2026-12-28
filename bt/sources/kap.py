"""Kamuyu Aydınlatma Platformu: bildirimler, şirket bilgileri, ortaklık yapısı."""
from __future__ import annotations

import datetime as dt
import html
import re
from typing import Dict, List, Optional

from ..core import cal, errors, htmlx, tr
from ..core.errors import FetchError
from ..core.http import fetch
from ..core.log import log

BASE = "https://www.kap.org.tr/tr"
CLASSES = {"FR": "Finansal rapor", "ODA": "Özel durum", "DG": "Diğer", "DUY": "Duyuru", "FON": "Fon"}


def _codes(s) -> List[str]:
    return [c for c in re.split(r"[,;\s]+", (s or "").strip()) if c and c != "-"]


def _rec(x: dict) -> dict:
    p = x.get("publishDate") or ""
    if p.startswith("Bugün"):
        p = p.replace("Bugün", cal.date().strftime("%d.%m.%Y"))
    elif p.startswith("Dün"):
        p = p.replace("Dün", (cal.date() - dt.timedelta(days=1)).strftime("%d.%m.%Y"))
    try:
        t = dt.datetime.strptime(p.strip(), "%d.%m.%Y %H:%M:%S")
    except ValueError:
        t = dt.datetime.strptime(p.strip()[:16], "%d.%m.%Y %H:%M")
    return {"idx": int(x["disclosureIndex"]), "ts": t.strftime("%Y-%m-%d %H:%M:%S"), "d": tr.ymd(t.date()), "title": tr.mend(x.get("kapTitle") or x.get("title")),
            "subject": x.get("subject") or "", "summary": tr.mend(x.get("summary")), "cls": x.get("disclosureClass") or "", "typ": x.get("disclosureType") or "",
            "cat": x.get("disclosureCategory") or "", "codes": _codes(x.get("stockCodes") or x.get("fundCode")), "related": _codes(x.get("relatedStocks")),
            "late": 1 if x.get("isLate") else 0, "attach": x.get("attachmentCount") or 0, "year": x.get("year"), "period": x.get("period")}


def _recs(v: list) -> List[dict]:
    """Tek bir bozuk kayıt bütün akışı durdurmaz; kayıtların çoğu okunamıyorsa biçim değişmiştir."""
    out, bad = [], []
    for x in v:
        if not x.get("disclosureIndex"):
            continue
        try:
            out.append(_rec(x))
        except (ValueError, TypeError, AttributeError) as e:
            bad.append(x["disclosureIndex"])
            log.warning("KAP kaydı okunamadı %s: %s", x["disclosureIndex"], e)
    if bad and len(bad) > len(out):
        raise FetchError(errors.CONTRACT, f"{len(bad)} bildirim okunamadı")
    return out


def disclosures(d0: dt.date, d1: dt.date, oid: str = "") -> List[dict]:
    b = {"fromDate": d0.isoformat(), "toDate": d1.isoformat()}
    if oid:
        b.update(memberType="IGS", mkkMemberOidList=[oid])
    r = fetch("kap", BASE + "/api/disclosure/members/byCriteria", body=b, expect="json", timeout=45)
    v = r.json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, str(v)[:120])
    return _recs(v)


def latest() -> List[dict]:
    """Son birkaç bildirim; yeni bir şey var mı diye hafif yoklama."""
    v = fetch("kap", BASE + "/api/disclosure/list/light", expect="json").json()
    return _recs(v) if isinstance(v, list) else []


def companies() -> List[dict]:
    """BIST şirketleri: {codes, title, city, auditor, oid, link}"""
    page = fetch("kap", BASE + "/bist-sirketler", expect="html", timeout=60).text()
    raw = page.replace('\\"', '"')
    link: Dict[str, str] = {}
    for m in re.finditer(r'href="/tr/sirket-bilgileri/ozet/([\w-]+)">(?:<div>)?([^<]+)<', page):
        link.setdefault(html.unescape(m.group(2)).strip(), m.group(1))
    out, seen = [], set()
    for m in re.finditer(r'\{"mkkMemberOid":"([0-9A-Fa-f]+)","kapMemberTitle":"(.*?)","relatedMemberTitle":(?:"(.*?)"|null),"stockCode":"(.*?)","cityName":(?:"(.*?)"|null)', raw):
        oid, title, aud, codes, city = m.groups()
        if oid in seen or not codes:
            continue
        seen.add(oid)
        title = html.unescape(title).replace("\\u0026", "&")
        cs = _codes(codes)
        out.append({"oid": oid, "title": title, "auditor": aud or "", "codes": cs, "city": city or "",
                    "link": link.get(title) or next((link[c] for c in cs if c in link), "")})
    if len(out) < 400:
        raise FetchError(errors.CONTRACT, f"Şirket listesinde {len(out)} kayıt")
    return out


def member(code: str) -> Optional[dict]:
    v = fetch("kap", f"{BASE}/api/member/filter/{code}", expect="json").json()
    return {"oid": v[0]["mkkMemberOid"], "title": v[0]["title"], "link": v[0]["permaLink"]} if v else None


def _clean(rows: List[List[str]]) -> List[List[str]]:
    out = []
    for r in rows:
        r = [c.strip() for c in r]
        if any(r):
            out.append(r)
    return out


def detail(idx: int) -> dict:
    """Bildirimin kendisi: tablolar, serbest metin ve ek dosyalar. Dış HTML arayüze hiç geçmez."""
    page = fetch("kap", f"{BASE}/Bildirim/{idx}", expect="html", timeout=45).text()
    body = re.sub(r"(?is)<script.*?</script>", " ", page)
    i = body.find("Gönderim Tarihi")
    if i > 0:
        body = body[i:]
    tables = []
    for t in htmlx.tables(body):
        rows = _clean(t["rows"])
        if rows:
            tables.append({"title": t["before"][-90:].strip(), "rows": rows[:400]})
    txt = htmlx.text(body)
    k = max(txt.find("Özet Bilgi"), 0)
    att = []
    for m in re.finditer(r'(?:href=")([^"]*(?:/api/file/download/|/BildirimPdf/|/api/BildirimEk)[^"]*)"[^>]*>(.*?)</a>', page, re.S):
        att.append({"url": m.group(1), "name": htmlx.text(m.group(2))[:120] or "Ek"})
    for m in re.finditer(r'\{\\"objId\\":\\"(\w+)\\",\\"fileName\\":\\"(.*?)\\"', page):
        att.append({"id": m.group(1), "name": m.group(2)})
    return {"idx": idx, "tables": tables, "text": txt[k:k + 20000], "files": att, "url": f"{BASE}/Bildirim/{idx}"}


def pdf(idx: int) -> bytes:
    return fetch("kap", f"{BASE}/api/BildirimPdf/{idx}", expect="pdf", timeout=60).body


def general(link: str) -> dict:
    """Şirketin KAP genel bilgi sayfası: faaliyet konusu, ortaklar, yönetim kurulu, bağlı ortaklıklar."""
    page = fetch("kap", f"{BASE}/sirket-bilgileri/genel/{link}", expect="html", timeout=45).text()
    ts = [dict(t, rows=_clean(t["rows"])) for t in htmlx.tables(page)]
    out = {"tables": [{"title": t["before"][-120:], "rows": t["rows"][:80]} for t in ts if len(t["rows"]) > 1], "text": htmlx.text(page)}
    return out
