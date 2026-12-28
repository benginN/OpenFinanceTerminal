"""HTML'den tablo ve düz metin çıkarma (standart kütüphane)."""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import List

_VOID = {"br", "img", "hr", "input", "meta", "link", "col", "wbr", "area", "base", "source"}


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: List[dict] = []
        self.stack: List[dict] = []
        self.skip = 0
        self.before = ""          # tablodan önceki son metin: çoğu sayfada başlık orada

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        a = dict(attrs)
        if tag == "table":
            t = {"id": a.get("id", ""), "cls": a.get("class", ""), "before": self.before.strip()[-160:], "rows": [], "row": None, "cell": None}
            self.stack.append(t)
            self.out.append(t)
        elif self.stack:
            t = self.stack[-1]
            if tag == "tr":
                self._endrow(t)
                t["row"] = []
            elif tag in ("td", "th"):
                self._endcell(t)
                if t["row"] is None:
                    t["row"] = []
                t["cell"] = []
                t["span"] = int(a.get("colspan") or 1) if str(a.get("colspan") or "1").isdigit() else 1
            elif tag in ("br", "p", "div", "li") and t["cell"] is not None:
                t["cell"].append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        if not self.stack:
            return
        t = self.stack[-1]
        if tag in ("td", "th"):
            self._endcell(t)
        elif tag == "tr":
            self._endrow(t)
        elif tag == "table":
            self._endrow(t)
            self.stack.pop()
            self.before = ""

    def handle_data(self, d):
        if self.skip:
            return
        if self.stack:
            c = self.stack[-1]["cell"]
            if c is not None:
                c.append(d)
        elif d.strip():
            self.before = (self.before + " " + d.strip())[-400:]

    @staticmethod
    def _endcell(t):
        if t["cell"] is not None:
            t["row"].append(re.sub(r"\s+", " ", "".join(t["cell"])).strip())
            t["row"].extend([""] * (min(t.get("span", 1), 40) - 1))
            t["cell"] = None

    def _endrow(self, t):
        self._endcell(t)
        if t["row"]:
            t["rows"].append(t["row"])
        t["row"] = None


def tables(s: str) -> List[dict]:
    """Sayfadaki tablolar: [{id, cls, before, rows}]"""
    p = _Tables()
    p.feed(s)
    p.close()
    return [{"id": t["id"], "cls": t["cls"], "before": t["before"], "rows": t["rows"]} for t in p.out]


def text(s: str) -> str:
    """Okunur düz metin: blok etiketleri satır sonu olur."""
    s = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table|section|article)>", "\n", s)
    s = re.sub(r"(?i)</(td|th)>", "\t", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    s = re.sub(r"[ \xa0]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n\n", s).strip()
