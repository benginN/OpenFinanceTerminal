"""Başka bilgisayara taşınacak tek dosyalık kopya. Program çalışırken de tutarlıdır: veritabanları anlık görüntüyle alınır."""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import zipfile
from pathlib import Path
from typing import Callable, Optional

from .. import KISA, VERSION
from . import kaynak, paths
from .errors import UserError

PARTS = ("bt", "web", "config", "docs", "istemci", "tests")
ROOT = {"README.md", "README.tr.md", "CONTRIBUTING.md", "SECURITY.md", "NOTICE", "LICENSE", "start.sh", "start.command", "start.bat", "baslat.sh", "baslat.command", "baslat.bat", ".gitattributes", ".gitignore"}      # köke konmuş ekstre ya da anahtar dosyası kişiselsiz kopyaya girmesin
ESKI_AD = {"baslat.sh", "baslat.command", "baslat.bat"}          # başlatıcıların eski adları; yalnız kendi kopyalarında durur, yayımlanan pakette start.* yeter
NOTLAR = ("docs/research/",)                     # çalışma notları; .gitattributes'taki export-ignore ile aynı liste
SKIP = {"__pycache__", ".DS_Store", ".git", "node_modules"}
ARTIK = (".pyc", ".tmp", ".bak", ".swp", ".orig", ".rej", "~")
STORE = {".woff2", ".png", ".zip", ".gz"}
OUT = paths.DATA / "kopya"


def _freeze(src: Path, tmp: Path) -> None:
    """Açık veritabanının tek andaki hali."""
    tmp.unlink(missing_ok=True)
    c = sqlite3.connect(str(src), timeout=60)
    try:
        c.execute("VACUUM INTO ?", (str(tmp),))
    finally:
        c.close()


def build(personal: bool = True, market: bool = True, dest: Optional[Path] = None, step: Callable[[float, str], None] = lambda p, s: None, acik: str = "") -> Path:
    """acik: herkese açık yayımlanacak paket. Veri ve kişisel kayıt girmez; koşulu programla okumayı yasaklayan sitelerin bağlantı dosyaları "yok" ise hiç konmaz,
    "kapali" ise konur ama yeni kurulumda kapalı gelir (kaynak.YAYIN). README ve NOTICE'taki listeler pakete giren bağlantılara göre yeniden yazılır."""
    if acik:
        personal = market = False
    cikan = kaynak.cikanlar(acik) if acik else ()
    OUT.mkdir(parents=True, exist_ok=True)
    name = f"{KISA}-{VERSION}-acik" if acik else f"{KISA}-{dt.datetime.now():%Y%m%d-%H%M}{'' if personal else '-kisisel-yok' if market else '-verisiz'}"
    out = Path(dest).expanduser() if dest else OUT / f"{name}.zip"
    if out.is_dir():
        out = out / f"{name}.zip"
    if not out.parent.is_dir():
        raise UserError(f"Klasör bulunamadı: {out.parent}")
    files = [p for p in sorted(paths.ROOT.iterdir()) if p.is_file() and p.name not in SKIP and p.suffix not in (".db", ".log") and (personal or p.name in ROOT) and (personal or p.name not in ESKI_AD)]
    for d in PARTS + ((".github",) if acik else ()):
        files += [p for p in sorted((paths.ROOT / d).rglob("*")) if p.is_file() and not SKIP & set(p.relative_to(paths.ROOT).parts) and not p.name.endswith(ARTIK) and not p.name.startswith("._")
                  and (personal or not p.relative_to(paths.ROOT).as_posix().startswith(NOTLAR))]
    files = [p for p in files if p.relative_to(paths.ROOT).as_posix() not in {Path("bt", "sources", x).with_suffix(".py").as_posix() for x in cikan}]
    dbs = [p for p, on in ((paths.MARKET_DB, market), (paths.USER_DB, personal)) if on and p.exists()]
    part, tmp = Path(str(out) + ".yarim"), OUT / f"anlik-{os.getpid()}.db"
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for i, p in enumerate(files):
                step(0.05 * i / len(files), "program dosyaları")
                yol = p.relative_to(paths.ROOT).as_posix()
                ad = f"{KISA}/{yol}"
                if acik and yol in kaynak.BELGE:
                    z.writestr(ad, kaynak.belge(yol, p.read_text(encoding="utf-8"), cikan))
                    continue
                if p.suffix == ".bat":                   # Windows, satır sonu CRLF olmayan dosyada etiketleri bulamayabiliyor
                    z.writestr(ad, p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
                    continue
                if p.suffix in (".sh", ".command"):      # Windows'ta hazırlanan kopya Mac ve Linux'ta da çift tıklanabilsin
                    zi = zipfile.ZipInfo.from_file(p, ad)
                    zi.create_system, zi.external_attr = 3, 0o100755 << 16
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    z.writestr(zi, p.read_bytes().replace(b"\r\n", b"\n"))
                    continue
                z.write(p, ad, zipfile.ZIP_STORED if p.suffix in STORE else None)
            total = sum(p.stat().st_size for p in dbs) or 1
            done = 0
            for p in dbs:
                step(0.05 + 0.95 * done / total, "veritabanının görüntüsü alınıyor")
                _freeze(p, tmp)
                size = tmp.stat().st_size
                zi = zipfile.ZipInfo.from_file(tmp, f"{KISA}/data/{p.name}")
                zi.compress_type = zipfile.ZIP_DEFLATED
                with open(tmp, "rb") as f, z.open(zi, "w", force_zip64=True) as g:
                    n = 0
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        g.write(b)
                        n += len(b)
                        step(0.05 + 0.95 * (done + p.stat().st_size * n / size) / total, "sıkıştırılıyor")
                done += p.stat().st_size
        os.replace(part, out)
    finally:
        tmp.unlink(missing_ok=True)
        part.unlink(missing_ok=True)
    for old in sorted(p for p in OUT.glob("*.zip") if p.name.startswith(KISA + "-2"))[:-2]:      # yalnız son iki kopya durur
        if old != out:
            old.unlink()
    return out
