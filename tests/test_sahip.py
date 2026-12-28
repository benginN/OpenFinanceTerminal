"""Kim alıyor, kim satıyor, kim düşeceğine oynuyor: SEC, BaFin, Fransa, İsveç, Norveç ve FINRA biçimleri, süzgeçler, cümleler. Örneklerin hepsi uydurmadır; hiçbir test ağa çıkmaz."""
import csv
import datetime as dt
import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from bt import fn
from bt.arac import sec13f
from bt.core import cache, cal, db, health, paths, req, settings, tr
from bt.core.db import mdb
from bt.core.errors import FetchError, Slow
from bt.fn import _sahip as F
from bt.model import aciga as K, avrupa as Y, edgar, f13, iceriden as I, inst, sahip, unluler as M, yurtdisi
from bt.sources import aciga as A, avrupa as B, secform as S

db.init()
fn.load_all()
BUGUN = dt.date(2026, 12, 27)
DE, DE2, FR = "DE000ZZZ0018", "DE000ZZZ0026", "FR0000099994"


def duz(bs):
    for b in bs or []:
        if b["t"] in ("row", "stack"):
            yield from duz(b["blocks"])
        else:
            yield b


def metin(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)


def form(kod="P", yon="A", q="1000", p="50", gun="2026-12-10", plan="0", kim=("DOE JOHN A",), bag="<isDirector>1</isDirector>", tur="4", ek="", cik="0000099999", dol="D"):
    """Tek satırlık yönetici bildirimi"""
    o = "".join(f"<reportingOwner><reportingOwnerId><rptOwnerCik>{7000 + i}</rptOwnerCik><rptOwnerName>{a}</rptOwnerName></reportingOwnerId><reportingOwnerRelationship>{bag}</reportingOwnerRelationship></reportingOwner>" for i, a in enumerate(kim))
    return (f"<?xml version='1.0'?><ownershipDocument><documentType>{tur}</documentType><issuer><issuerCik>{cik}</issuerCik><issuerTradingSymbol>zsa</issuerTradingSymbol></issuer>{o}<aff10b5One>{plan}</aff10b5One><nonDerivativeTable>"
            f"<nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle><transactionDate><value>{gun}</value></transactionDate><transactionCoding><transactionCode>{kod}</transactionCode></transactionCoding>"
            f"<transactionAmounts><transactionShares><value>{q}</value></transactionShares><transactionPricePerShare><value>{p}</value></transactionPricePerShare><transactionAcquiredDisposedCode><value>{yon}</value></transactionAcquiredDisposedCode></transactionAmounts>"
            f"<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts><ownershipNature><directOrIndirectOwnership><value>{dol}</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction>{ek}"
            "</nonDerivativeTable></ownershipDocument>").encode()


def defter(*bs, cik=99999, bas=20251227):
    """form() çıktılarından işlem listesi; her biri kendi numarasıyla, sonraki daha yeni"""
    v = {}
    for i, b in enumerate(bs):
        f = S.form4(b)
        v[f"{i:03d}"] = [20261212, f["cik"], int(f["plan"]), f["kim"], f["x"], int(f["tur"].endswith("/A"))]
    return I._islemler(cik, v, bas)


def deger(xs):
    return [I.Deger(x, abs(x.q) * x.p if x.p else None, None, None) for x in xs]


class Kurulu(unittest.TestCase):
    """Uydurma birkaç hisse ve bugünü 27 Aralık 2026 olan takvim"""

    def setUp(self):
        for p in (mock.patch.object(cal, "date", return_value=BUGUN), mock.patch.object(cal, "today", return_value=20261227), mock.patch("bt.core.http.fetch", side_effect=AssertionError("ağa çıkıldı"))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.temizle)
        self.temizle()
        for sym, kind, code, ad, ccy, grp, isin, meta in (
                ("US:ZSA", "US", "ZSA", "Zeta Inc.", "USD", "US", "US9999999999", {}), ("US:ZSB", "US", "ZSB", "Beta Corp", "USD", "US", "", {}), ("INT:ZSD.DE", "INT", "ZSD.DE", "Zeta Deneme AG", "EUR", "DE", DE, {}),
                ("INT:ZSE.DE", "INT", "ZSE.DE", "Ikiz AG", "EUR", "DE", DE2, {}), ("INT:ZSF.PA", "INT", "ZSF.PA", "Zeta France SA", "EUR", "FR", FR, {}), ("INT:ZSJ.T", "INT", "ZSJ.T", "Zeta Japan", "JPY", "JP", "", {}),
                ("INT:ZSL.L", "INT", "ZSL.L", "Zeta plc", "GBp", "GB", "", {}), ("INT:ZSN.PA", "INT", "ZSN.PA", "Zeta Nederland NV", "EUR", "FR", "NL0000099999", {})):
            mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy,grp,active,isin,meta,fold) VALUES(?,?,?,?,?,?,1,?,?,?)", sym, kind, code, ad, ccy, grp, isin, json.dumps(meta), "zsah " + tr.fold(code + " " + ad))
        inst.clear()

    def temizle(self):
        mdb.ex("DELETE FROM inst WHERE fold LIKE 'zsah %'")
        mdb.ex("DELETE FROM kv WHERE substr(k,1,6)='sahip:'")
        inst.clear()
        M._bellek.clear()
        for m, ad, v in ((K, "_ftd_bellek", (0.0, {}, 0, None)), (M, "_kus", (0.0, {})), (I, "_kume", ("", None)), (I, "_bellek", (0.0, {})), (I, "_dizin", ("", {}))):
            setattr(m, ad, v)
        K._kod.clear()
        K._orta.clear()
        K._yazim = (-1.0, {})


class YoneticiForm(unittest.TestCase):
    def test_okuma(self):
        f = S.form4(form(plan="1", bag="<isOfficer>true</isOfficer><isTenPercentOwner>1</isTenPercentOwner><officerTitle>CEO</officerTitle>"))
        self.assertEqual((f["cik"], f["kod"], f["plan"], f["tur"]), (99999, "ZSA", True, "4"))
        self.assertEqual(f["kim"], [[7000, "DOE JOHN A", S.YONETICI | S.ORTAK10, "CEO"]])
        self.assertEqual(f["x"], [[20261210, "P", "A", 1000.0, 50.0, 5000.0, False, "Common Stock"]])
        with self.assertRaises(FetchError):
            S.form4(b"<html>Bad")

    def test_alis_ve_satis_yalniz_borsadaki(self):
        """Ücret (A), hak kullanımı (M) ve vergi kesintisi (F) ne alış ne satış."""
        V = deger(defter(form(), form("A", "A"), form("M", "A"), form("F", "D"), form("S", "D", plan="1", kim=("ROE JANE",))))
        s = I.say(V, 20260901)
        self.assertEqual((s.alan, s.al, s.satan, s.sat, s.plan), (1, 50000.0, 1, 50000.0, 50000.0))
        self.assertEqual({v.x.k for v in V}, {"P", "A", "M", "F", "S"})

    def test_duzeltme_ayni_gunun_yerine_gecer(self):
        xs = defter(form(q="1000"), form(q="1200", tur="4/A"))
        self.assertEqual([x.q for x in xs if x.k == "P"], [1200.0])

    def test_fon_ile_yoneticisi_bir_kez(self):
        """Aynı işlemi fon ve onu yöneten kurul üyesi ayrı ayrı bildirir."""
        a = form(bag="<isTenPercentOwner>1</isTenPercentOwner>", kim=("ZETA CAPITAL FUND LP",))
        b = form(dol="I").replace(b"<rptOwnerCik>7000<", b"<rptOwnerCik>7009<")
        xs = defter(a, b)
        self.assertEqual([(x.kc, x.yon) for x in xs], [(7009, True)])

    def test_baska_sirketteki_islem_sayilmaz(self):
        self.assertEqual(defter(form(cik="0000012345")), [])

    def test_ad(self):
        for a, b in (("COOK TIMOTHY D", "Timothy D Cook"), ("van der Berg Anna", "Anna van der Berg"), ("SMITH JOHN JR", "John Smith Jr"), ("BlackRock Inc.", "BlackRock Inc.")):
            self.assertEqual(I.ad(a), b)
        self.assertEqual([I.gorev(S.YONETICI, "Chief Financial Officer"), I.gorev(S.KURUL), I.gorev(S.ORTAK10), I.gorev(0)], ["Mali işler (CFO)", "Kurul üyesi", "%10'dan büyük ortak", "Bildirimde yazmıyor"])

    def test_cumle(self):
        """Sınırlar: iki alan ve satan yok → iyi; yalnız satış kötü sayılmaz; plan ayrıca söylenir."""
        with mock.patch.object(cal, "date", return_value=BUGUN):
            iki = defter(form(), form().replace(b"7000", b"7001").replace(b">1000<", b">2000<"))
            s, ton = I.cumle(deger(iki), 90)
            self.assertEqual((s[0], ton), ("Son 3 ayda 2 yönetici borsadan kendi parasıyla 150 bin $ değerinde hisse aldı; satan yok.", "good"))
            self.assertEqual(I.cumle(deger(iki[:1]), 90)[1], "mid")
            s, ton = I.cumle(deger(defter(form("S", "D", plan="1"))), 90)
            self.assertEqual((s, ton), (["Son 3 ayda hisse alan yönetici yok; 1 yönetici 50,0 bin $ değerinde sattı.", "Satışların tamamı aylar önce verilmiş otomatik talimatla yapıldı; bugünkü görüşlerini göstermez."], "mid"))
            self.assertEqual(I.cumle([], 90), (["Son 3 ayda borsadan alan ya da satan yönetici yok."], "yok"))
            self.assertIn("150 bin €", I.cumle(deger(iki), 90, None, "€")[0][0])


def satir(cik, gun, k, kc, adet, fiyat, bag=S.KURUL, ad="KISI", unvan="", plan=0, kod="ZSA"):
    """uc_aylik() satırı"""
    return [kod, cik, f"Şirket {cik}", gun, k, kc, f"{ad} {kc}" if ad == "KISI" else ad, bag, unvan, float(adet), float(adet * fiyat), float(fiyat), float(fiyat), plan, f"n{kc}{gun}"]


class Kumeler(Kurulu):
    def test_birlikte_alanlar(self):
        """En az üç yönetici, kişi başına 25 bin dolar; toplu alımlar elenir."""
        iyi = [satir(1, 20260805 + i, "P", 10 + i, 1000, 40 + i) for i in range(3)]
        az = [satir(2, 20260805 + i, "P", 20 + i, 1000, 40 + i) for i in range(2)]
        kucuk = [satir(3, 20260805 + i, "P", 30 + i, 10, 40 + i) for i in range(4)]
        arz = [satir(4, 20260805, "P", 40 + i, 2000, 17) for i in range(5)]                             # halka arz: aynı gün aynı fiyat
        ortak = [satir(5, 20260805 + i, "P", 50 + i, 1000, 40 + i, S.ORTAK10 | S.KURUL) for i in range(3)]
        with mock.patch.object(I, "kod", side_effect=lambda c, y: y), mock.patch.object(I, "tutar_saglam", return_value=True):
            ks, elenen = I.gruplar(iyi + az + kucuk + arz + ortak + [satir(1, 20260901, "S", 10, 100, 50)])
        self.assertEqual([(k.cik, k.kisi, k.tutar, k.gun, k.sat) for k in ks], [(1, 3, 123000.0, 3, 5000.0)])
        self.assertEqual(elenen, 1)

    def test_ayni_alis_uc_kez_bildirilir(self):
        """Fon, yöneten şirket ve kurucusu aynı alışı ayrı ayrı bildirir: biri kalır. İki gerçek yönetici ayrı kalır."""
        fon = [satir(1, 20260805, "P", 60 + i, 1000, 40, S.ORTAK10, a) for i, a in enumerate(("Zeta Fund LP", "Zeta Capital LLC", "DOE JOHN"))]
        self.assertEqual(len(I.tekil(fon)), 1)
        self.assertEqual(len(I.tekil([satir(1, 20260805, "P", 70, 1000, 40), satir(1, 20260805, "P", 71, 1000, 40)])), 2)

    def test_ceyrekte(self):
        cache.write("sahip:345", {"q": "2026q3", "x": [satir(99999, 20260805, "P", 1, 1000, 50), satir(99999, 20260806, "S", 2, 2000, 50, plan=1), satir(99999, 20260806, "P", 3, 9999, 50, S.ORTAK10)]}, "SEC")
        s, q = I.ceyrekte(99999)
        self.assertEqual((q, s), ("2026q3", I.Say(1, 50000.0, 1, 100000.0, 100000.0)))
        self.assertEqual(I.ceyrek(q), "Temmuz–Eylül 2026")


def tablo13(xs, duz=""):
    """Kurumun bildirimi: [(ad, cusip, tutar, adet, satım mı)]"""
    t = "".join(f"<infoTable><nameOfIssuer>{a}</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>{c}</cusip><value>{v}</value><shrsOrPrnAmt><sshPrnamt>{q}</sshPrnamt><sshPrnamtType>{'PRN' if o == 'T' else 'SH'}</sshPrnamtType></shrsOrPrnAmt>{'<putCall>Put</putCall>' if o == 'P' else ''}</infoTable>" for a, c, v, q, o in xs)
    bas = f"<edgarSubmission><amendmentInfo><amendmentType>{duz}</amendmentType></amendmentInfo></edgarSubmission>" if duz else "<edgarSubmission/>"
    return f"<SEC-DOCUMENT>\n<XML>\n{bas}\n</XML>\n<XML>\n<informationTable xmlns=\"http://www.sec.gov/edgar/document/thirteenf/informationtable\">{t}</informationTable>\n</XML>".encode()


class Unluler(Kurulu):
    def bildirim(self, no, donem, tur="13F-HR", gun=20261114):
        return edgar.Bildirim(*[{"no": no, "tur": tur, "gun": gun, "donem": donem, "ts": float(gun)}.get(f, "") for f in edgar.Bildirim._fields])

    def kur(self, xs):
        """xs: [(numara, dönem, tür, gün, içerik)]"""
        bs = [self.bildirim(n, d, t, g) for n, d, t, g, _ in xs]
        ic = {n: b for n, _, _, _, b in xs}
        with mock.patch.object(edgar, "_oku", return_value={"d": [tuple(b) for b in bs]}), mock.patch.object(M.sec, "al", side_effect=lambda u, *a, **k: mock.Mock(body=ic[u.rsplit("/", 1)[-1][:-4]])):
            v = M._cek(M.Kurum(1067983, "Deneme", "Kişi"))
        cache.write("sahip:13f:1067983", v, "SEC")
        M._bellek.clear()
        return M.portfoy(M.Kurum(1067983, "Deneme", "Kişi"))

    def test_iki_ceyrek(self):
        """Yeni alınan, artırılan, azaltılan, çıkılan; opsiyon ayrı durur, tahvil anaparası alınmaz."""
        a, b, c, d, e = "111111111", "222222222", "333333333", "444444444", "555555555"
        P = self.kur([("q3", 20260930, "13F-HR", 20261114, tablo13([("A CO", a, 600, 60, ""), ("B CO", b, 300, 20, ""), ("C CO", c, 100, 10, ""), ("E CO", e, 50, 5, ""), ("A CO", a, 900, 90, "P"), ("BOND", "666666666", 5000, 5000, "T")])),
                      ("q2", 20260630, "13F-HR", 20260814, tablo13([("A CO", a, 400, 40, ""), ("B CO", b, 300, 40, ""), ("C CO", c, 100, 10, ""), ("D CO", d, 200, 20, "")]))])
        self.assertEqual([(x.c, x.ne, round(x.w, 2)) for x in P.x], [(a, "artti", 57.14), (b, "azaldi", 28.57), (c, "ayni", 9.52), (e, "yeni", 4.76)])
        self.assertEqual(([x.c for x in P.cikan], P.t, P.once, [(x.c, x.ops, x.t) for x in P.ops]), ([d], 1050.0, 1000.0, [(a, "P", 900.0)]))
        s = F.unlu_cumle(P)
        self.assertEqual(s[1], "Son çeyrekte 1 hisseyi yeni aldı, 1 hisseden tamamen çıktı.")
        self.assertTrue(s[0].startswith("Deneme 30 Eyl 2026 günü 1,05 bin $ değerinde 4 hisse tutuyordu."), s[0])

    def test_duzeltme_ve_ekleme(self):
        """RESTATEMENT önceki listenin yerine geçer, NEW HOLDINGS üstüne eklenir."""
        P = self.kur([("x1", 20260930, "13F-HR", 20261101, tablo13([("A CO", "111111111", 600, 60, "")])), ("x2", 20260930, "13F-HR/A", 20261110, tablo13([("B CO", "222222222", 300, 30, "")], "RESTATEMENT")),
                      ("x3", 20260930, "13F-HR/A", 20261120, tablo13([("B CO", "222222222", 100, 10, ""), ("C CO", "333333333", 50, 5, "")], "NEW HOLDINGS"))])
        self.assertEqual([(x.c, x.q, x.t) for x in P.x], [("222222222", 40.0, 400.0), ("333333333", 5.0, 50.0)])
        self.assertEqual((P.once, {x.ne for x in P.x}), (None, {"?"}))                                        # önceki çeyrek elde yok: değişim söylenmez

    def test_bin_dolarla_yazan(self):
        with mock.patch.object(M, "kusip", return_value={"111111111": "ZSA"}), mock.patch.object(M, "_kapanis", return_value=(10.0, 11.0)):
            self.assertEqual(M._deger({"111111111|": ["A", "", 100.0, 1.0]}, 20260930), {"111111111|": 1000.0})

    def test_bul(self):
        for q in ("Berkshire", "buffett", "Warren Buffett", "berkshire hathaway", "1067983"):
            self.assertEqual(M.bul(q).cik, 1067983, q)
        self.assertIsNone(M.bul("koç"))
        self.assertEqual(len({k.cik for k in M.liste()}), len(M.liste()))
        for k in M.liste():                                                                                  # ekrandaki bağlantı aynı yatırımcıyı açar
            self.assertEqual(M.bul(M.komut(k)[4:]), k)

    def test_ton(self):
        d = lambda ne, q=1.0: (mock.Mock(k=M.Kurum(1, "Deneme", ""), d=20260930), mock.Mock(ne=ne, q=q, ops="", t=10.0, w=5.0))
        ton = lambda *ne: M.cumle("ZSA", [d(n, 0.0 if n == "cikti" else 1.0) for n in ne], 20, 20260930)[1]
        self.assertEqual([ton("artti", "yeni"), ton("artti", "yeni", "azaldi"), ton("cikti", "azaldi"), ton("ayni"), ton()], ["good", "mid", "bad", "mid", "yok"])


class Ozet13F(Kurulu):
    def test_arac_ve_okuyan(self):
        """Toplu dosya → birkaç tablo → ekranın okuduğu özet. Geçersiz kalmış bildirim ve başka çeyrek sayılmaz."""
        def tsv(xs):
            f = io.StringIO()
            w = csv.DictWriter(f, list(xs[0]), delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None)
            w.writeheader()
            w.writerows(xs)
            return f.getvalue()
        sub = lambda a, c, t, g, q="30-SEP-2026": dict(ACCESSION_NUMBER=a, FILING_DATE=g, SUBMISSIONTYPE=t, CIK=c, PERIODOFREPORT=q)
        kap = lambda a, ad, d="": dict(ACCESSION_NUMBER=a, ISAMENDMENT="Y" if d else "N", AMENDMENTTYPE=d, FILINGMANAGER_NAME=ad)
        bil = lambda a, c, q, p="", t="SH": dict(ACCESSION_NUMBER=a, NAMEOFISSUER="ZETA INC", CUSIP=c, VALUE="1", SSHPRNAMT=str(q), SSHPRNAMTTYPE=t, PUTCALL=p)
        z = "999999999"
        with tempfile.TemporaryDirectory() as t, mock.patch("builtins.print"):
            with zipfile.ZipFile(t + "/a.zip", "w") as f:
                f.writestr("SUBMISSION.tsv", tsv([sub("a1", "1", "13F-HR", "01-NOV-2026"), sub("a2", "1", "13F-HR/A", "10-NOV-2026"), sub("a3", "1", "13F-HR/A", "12-NOV-2026"), sub("b1", "2", "13F-HR", "02-NOV-2026"), sub("c1", "3", "13F-HR", "02-NOV-2026", "30-JUN-2026")]))
                f.writestr("COVERPAGE.tsv", tsv([kap("a1", "BIR"), kap("a2", "BIR", "RESTATEMENT"), kap("a3", "BIR", "NEW HOLDINGS"), kap("b1", "IKI"), kap("c1", "UC")]))
                f.writestr("INFOTABLE.tsv", tsv([bil("a1", z, 999), bil("a2", z, 100), bil("a3", z, 20), bil("b1", z, 300), bil("b1", z, 70, "Put"), bil("b1", z, 5000, t="PRN"), bil("c1", z, 4000)]))
            out = Path(t) / f13.AD
            self.assertEqual(sec13f.main([t + "/a.zip", str(out)]), 0)
            mdb.ex("UPDATE inst SET isin='US9999999990' WHERE sym='US:ZSA'")
            M._kus = (0.0, {})
            with mock.patch.object(paths, "DATA", Path(t)):
                x = f13.tutan("ZSA")
                self.assertEqual((x.d, x.n, x.q, x.top, x.once_n), (20260930, 2, 420.0, [("IKI", 300), ("BIR", 120)], None))
                self.assertEqual(f13.tutan("ZSA", "P").q, 70.0)
                self.assertIsNone(f13.tutan("ZSB"))
                iki = Path(t) / "yeni.sqlite"
                sec13f.main([t + "/a.zip", str(iki), str(out)])
                iki.replace(out)
                self.assertEqual((f13.tutan("ZSA").once_n, f13.tutan("ZSA").once_q), (2, 420.0))
                out.write_bytes(b"bozuk")
                self.assertIsNone(f13.tutan("ZSA"))
        self.assertFalse(f13.var())                                                                          # dosya yoksa ekran ünlülerle yetinir
        self.assertEqual(F.kurumlar("ZSA", None), [])


def amf(ozel, n=1100):
    """AMF dosyası: istenen satırlar ve boyu denetimi geçsin diye ilgisiz bir şirketin satırları"""
    bas = "Detenteur;LEI;Emetteur;Ratio;ISIN;Debut pub;Date position;Fin pub".split(";")
    f = io.StringIO()
    w = csv.writer(f, delimiter=";")
    w.writerow(bas)
    for i in range(n):
        w.writerow([f"Dolgu {i}", "", "Dolgu SA", "0,6", "FR0000088888", "2024-01-02", "2024-01-02", "2024-02-01"])
    for kim, p, a, z in ozel:
        w.writerow([kim, "", "ZETA FRANCE", p, FR, a, a, z])
    return f.getvalue().encode("utf-8")


class Kayitlar(Kurulu):
    def test_fransa(self):
        """Binde beşin altına inen pozisyon kapanmış sayılır; toplam, bugünkü pozisyonların toplamına eşittir."""
        v = A.fransa(amf([("Fon A", "0,60", "2026-09-01", "2026-10-01"), ("Fon A", "1,20", "2026-10-01", ""), ("Fon B", "0,80", "2026-09-10", "2026-11-05"), ("Fon B", "0,49", "2026-11-05", "2026-11-06"), ("Fon C", "0,55", "2026-11-20", "")]))
        x = v[FR]
        self.assertEqual(x["k"], [["Fon A", 1.2, 20261001], ["Fon C", 0.55, 20261120]])
        self.assertEqual(x["s"], [[20260901, 0.6], [20260910, 1.4], [20261001, 2.0], [20261105, 1.2], [20261120, 1.75]])
        self.assertAlmostEqual(sum(q[1] for q in x["k"]), x["s"][-1][1])
        self.assertEqual(A.fransa(amf([("Fon A", "0,60", "2026-09-01", "")]), 20261101)[FR]["s"], [[20260901, 0.6]])      # serinin başladığı günden önceki düzey kaybolmaz
        for b in (b"", b"<html>", amf([], 10)):
            with self.assertRaises(FetchError):
                A.fransa(b)

    def test_unutulmus_pozisyon(self):
        """Kayıtlarda 2019'dan kalma, kapandığı hiç bildirilmemiş pozisyonlar var: iki yıl yenilenmeyen sayılmaz, toplamdan da düşer."""
        v = A.ayikla({"A": {"ad": "a", "k": [["Yeni", 1.0, 20261201], ["Eski", 0.6, 20190121]], "s": [[20190121, 0.6], [20261201, 1.6]]}, "B": {"ad": "b", "k": [["Artık yıl", 0.8, 20240229]], "s": [[20240229, 0.8]]}}, 20261227)
        self.assertEqual((v["A"]["k"], v["A"]["s"]), ([["Yeni", 1.0, 20261201]], [[20190121, 0.6], [20210121, 0.0], [20261201, 1.0]]))
        self.assertEqual((v["B"]["k"], v["B"]["s"]), ([], [[20240229, 0.8], [20260228, 0.0]]))

    def test_isini_degisen_sirket_bir_kez(self):
        """Hisseler birleştirilince ISIN değişir; eski ISIN'de açık kalan kayıt ikinci bir şirket gibi görünmez."""
        x = lambda ad, d=20261201: {"ad": ad, "k": [["Fon", 1.0, d]], "s": [[d, 1.0]]}
        with mock.patch.object(A, "kayitlar", return_value={FR: x("ZETA FRANCE SA"), "FR0000088887": x("ZETA FRANCE"), "FR0000077777": x("BAŞKA")}):
            self.assertEqual(sorted(K._tazele("FR")["x"]), ["FR0000077777", FR])

    def test_fon_adi(self):
        cache.write("sahip:aciga:SE", {"gun": 20261222, "x": {"SE1": {"ad": "x", "k": [["JPMorgan Asset Management (UK) Ltd", 1.0, 20261201]], "s": []}}}, "FI")
        self.assertEqual([K.fon_adi(x) for x in ("JPMORGAN ASSET MANAGEMENT (UK) LIMITED", "AIR FRANCE KLM", "Fon A")], ["JPMorgan Asset Management (UK) Ltd", "Air France KLM", "Fon A"])

    def test_norvec(self):
        r = [{"isin": f"NO00000{i:05d}", "issuerName": f"Şirket {i}", "events": [{"date": "2026-12-01T00:00:00", "shortPercent": 0.7, "activePositions": [{"positionHolder": "Fon  A", "shortPercent": 0.7, "date": "2026-12-01"}]},
                                                                                {"date": "2026-11-01T00:00:00", "shortPercent": 1.1, "activePositions": []}]} for i in range(12)]
        x = A.norvec(json.dumps(r).encode())["NO0000000003"]
        self.assertEqual((x["k"], x["s"]), ([["Fon A", 0.7, 20261201]], [[20261101, 1.1], [20261201, 0.7]]))
        with self.assertRaises(FetchError):
            A.norvec(b"[]")

    def test_isvec_gun_gun_birikir(self):
        """Kurum yalnız bugünü yayımlar: dünkü toplam elde kalır, listeden çıkanın toplamı sıfıra iner."""
        y = lambda *q: {i: {"ad": i, "k": [["Fon", p, d]], "s": [[d, p]]} for i, p, d in q}
        with mock.patch.object(A, "kayitlar", return_value=y(("SE1", 1.0, 20261210), ("SE2", 2.0, 20261211))):
            cache.write("sahip:aciga:SE", K._tazele("SE"), "FI")
        with mock.patch.object(A, "kayitlar", return_value=y(("SE1", 1.5, 20261221))):
            v = K._tazele("SE")
        self.assertEqual((v["x"]["SE1"]["s"], v["x"]["SE2"]), ([[20261210, 1.0], [20261221, 1.5]], {"ad": "SE2", "k": [], "s": [[20261211, 2.0], [20261227, 0.0]]}))

    def yaz(self, *k):
        cache.write("sahip:aciga:FR", {"gun": 20261222, "x": {FR: {"ad": "ZETA FRANCE", "k": [list(q) for q in k], "s": [[20260901, 1.0], [20261201, round(sum(q[1] for q in k), 2)]]}}}, "AMF")

    def test_cumle_ve_ton(self):
        self.yaz(("MARSHALL WACE LLP", 3.0, 20261201), ("Fon B", 2.0, 20261115))
        r = inst.get("INT:ZSF.PA")
        s, ton = K.cumle(K.avrupa(r, None), "Zeta")
        self.assertEqual((s[0], ton), ("2 fon Zeta hissesinin düşeceğine oynuyor; açığa sattıkları hisse şirketin %5,0 kadarı. En büyüğü Marshall Wace LLP, %3,00.", "bad"))
        self.assertEqual(s[-1], "Üç ay önce %1,0 idi: bahis büyüyor.")
        self.yaz(("Fon B", 4.9, 20261115))
        self.assertEqual(K.cumle(K.avrupa(r, None), "Zeta")[1], "mid")                                      # eşik %5
        self.assertEqual(sahip.dususe(r)["ton"], "mid")
        self.assertIsNone(K.avrupa(inst.get("INT:ZSN.PA"), None))                                              # Hollanda ISIN'i: "bahis yok" denemez
        o = fn.run("ACS", {"s": "INT:ZSN.PA"})
        self.assertIn("Fransa kaydında yok", o["error"]["msg"])

    def test_fon_ekrani(self):
        self.yaz(("MARSHALL WACE LLP", 3.0, 20261201))
        self.assertEqual(K.anahtar("Marshall Wace LLP"), K.anahtar("MARSHALL WACE L.L.P."))
        with mock.patch.object(K, "ulke", side_effect=Slow("x")):
            o = fn.run("ACS", {"f": "marshall_wace"})
        self.assertIn("Marshall Wace LLP 1 hissenin düşeceğine oynadığını açıkladı", metin(o["blocks"]))
        self.assertIn("liste eksik olabilir", metin(o))


class Finra(Kurulu):
    def test_yayim_gunu(self):
        """Olmayan dosya sorulmaz: sayım gününden on dört gün sonra çıkmış sayılır."""
        g = lambda *d: A.finra_gunu(dt.date(*d)).isoformat()
        self.assertEqual([g(2026, 12, 27), g(2026, 12, 29), g(2027, 1, 14), g(2026, 3, 13)], ["2026-11-30", "2026-12-15", "2026-12-31", "2026-02-27"])

    def test_kapali_gelir(self):
        """Koşulu yalnız ticari olmayan kullanıma izin verir: kullanıcı açana kadar istek gitmez, eski ayarı olanda da."""
        self.addCleanup(settings.set, "kapali", settings.default("kapali"))
        settings.set("kapali", settings.default("kapali"))
        self.assertTrue(health.closed("finra"))
        self.assertFalse(K.acik())
        with mock.patch.object(settings, "load", return_value=None):                                             # ayarını bu kaynak gelmeden önce kaydetmiş kullanıcı
            settings.set("kapali", "yahoo")
            self.assertFalse(K.acik())
            self.assertEqual(settings.get("kapali"), "finra yahoo")
        settings.set("kapali", "")                                                                              # kullanıcı açtı: bir daha kapatılmaz
        self.assertTrue(K.acik())

    def test_okuma(self):
        s = "accountingYearMonthNumber|symbolCode|currentShortPositionQuantity|previousShortPositionQuantity|averageDailyVolumeQuantity|daysToCoverQuantity\n" + "".join(f"20261130|K{i}|{i}|1|10|1.5\n" for i in range(5000)) + "20261130|BRK/B|100|80|50|2.0\n20261130|BOS|x|1|1|1\n"
        with mock.patch.object(A, "fetch", return_value=mock.Mock(body=s.encode())) as f:
            v = A.finra(BUGUN)
        self.assertEqual((v["gun"], v["v"]["BRK.B"], "BOS" in v["v"]), (20261130, [100, 80, 50, 2.0], False))
        self.assertIn("shrt20261130.csv", f.call_args[0][1])
        with mock.patch.object(A, "fetch", return_value=mock.Mock(body=b"<html>")), self.assertRaises(FetchError):
            A.finra(BUGUN)

    def test_ton(self):
        a = lambda oran, orta: K.acik_cumle(K.Acik(1000, 800, 5.6, oran, orta), "ZSA")
        self.assertEqual([a(10, 5)[1], a(9.9, 2)[1], a(12, 7)[1]], ["bad", "mid", "mid"])
        self.assertEqual(a(10, 5)[0][-1], "İki hafta öncekinden %25 çok.")


class TeslimEdilemeyen(Kurulu):
    def test_dosya(self):
        f = io.BytesIO()
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("x.txt", "SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE\n20261130|12345678|ZSA|1500|ZETA|12.5\nTrailer record count 1\n")
        self.assertEqual(S.takas(f.getvalue()), [[20261130, "012345678", "ZSA", 1500, "ZETA", 12.5]])

    def test_uyari_kosulu(self):
        """Beş takas günü üst üste, hem on bin paydan hem şirketin %0,5'inden çok."""
        o = lambda *q: [x / 1e6 * 100 for x in q]
        q = (0, 11000, 12000, 13000, 14000, 15000, 0)
        self.assertEqual(K._ust(q, o(*q)), 5)
        self.assertEqual(K._ust((9000,) * 9, [0.9] * 9), 0)
        d = [20261101 + i for i in range(7)]
        c = lambda q, n=1e6: K.teslim_cumle(K.Teslim(d, list(q), [x / n * 100 for x in q], K._ust(q, [x / n * 100 for x in q]), None), "ZSA")
        self.assertEqual(c(q)[1], "bad")
        self.assertIn("5 gün üst üste şirketin %0,5'ini aştı", c(q)[0])
        self.assertEqual([c((0, 11000, 0, 0, 0, 0, 0))[1], c(q, 1e9)[1], c((0,) * 7)[1]], ["mid", "mid", "yok"])


BAS_DE = "Emittent;Bafin-ID;ISIN;Meldepflichtiger;Position / Status;Art des Instruments;Art des Geschäfts;Durchschnittspreis;Aggregiertes Volumen;Mitteilungsdatum;Datum des Geschäfts;Ort des Geschäfts;Datum der Aktivierung"


def bafin(*xs):
    return ("\ufeff" + BAS_DE + "\n" + "\n".join(";".join(x) for x in xs)).encode("utf-8")


class Avrupa(Kurulu):
    def test_almanya(self):
        s = lambda **k: [{"ad": "Zeta Deneme AG", "id": "1", "isin": DE, "kim": "Muster, Dr. Eva", "g": "Vorstand", "a": "Aktie", "t": "Kauf", "p": "100,50 EUR", "v": "16.450,20 EUR", "m": "11.12.2026", "d": "10.12.2026", "y": "Xetra", "z": ""}.get(x) if x not in k else k[x] for x in "ad id isin kim g a t p v m d y z".split()]
        v = B.almanya(bafin(s(), s(t="Verkauf"), s(t="Sonstiges"), s(a="Schuldtitel"), s(y="Außerhalb eines Handelsplatzes"), s(d="")))
        self.assertEqual([(x[6], x[11]) for x in v], [("P", True), ("S", True), ("D", True), ("P", False)])
        self.assertEqual((v[0][:6], round(v[0][7], 2), v[0][8:11]), ([20261210, 20261211, DE, "Zeta Deneme AG", "Muster, Dr. Eva", "yonetim"], 163.68, [100.5, 16450.2, "EUR"]))
        with self.assertRaises(FetchError):
            B.almanya(b"<html>")

    def test_isvec(self):
        """Yalnız geçerli hisse işlemi; pay programına bağlı olan alış sayılmaz, yakını ayrı durur."""
        bas = "Publication date;Issuer;Person discharging managerial responsibilities;Position;Closely associated;Status;Nature of transaction;Intrument type;ISIN;Transaction date;Volume;Unit;Price;Currency;Trading venue;Linked to share option programme"
        s = lambda **k: ";".join({"f": "11/12/2026 10:00:00", "s": "Zeta AB", "k": "Anna Test", "p": "Chief Executive Officer", "y": "", "d": "Current", "n": "Acquisition", "t": "Share", "i": "SE0000099999", "g": "10/12/2026 00:00:00", "q": "100", "u": "Quantity", "x": "50.5", "c": "SEK", "v": "NASDAQ", "o": "", **k}[z] for z in "fskpydntigquxcvo")
        b = "\n".join([bas, s(), s(d="Revised"), s(o="Yes"), s(n="Disposal", y="Yes"), s(t="Bond"), s(v="Outside a trading venue", p="Member of the Board")]).encode("utf-16")
        self.assertEqual([(x[5], x[6], x[9], x[11]) for x in B.isvec(b)], [("yonetim", "P", 5050.0, True), ("yonetim", "D", 5050.0, True), ("yakin", "S", 5050.0, True), ("kurul", "P", 5050.0, False)])

    def ortak(self, *xs):
        cache.write("sahip:av:ortak", B.ortak_satirlari([[a, "", "", k, "", "", f"{o}", "0,0", f"{o}", g] for a, k, o, g in xs]), "BaFin")

    def test_ortaklar(self):
        """Aynı gün aynı oranı bildirenler tek satır: vakıf ile başkanı aynı payı bildirir. Oranlar hiçbir yerde toplanmaz."""
        self.ortak(("Zeta Deneme Aktiengesellschaft", "Zeta Stiftung", "26,40", "21.06.2022"), ("Zeta Deneme Aktiengesellschaft", "Muster, Dr. Eva", "26,40", "21.06.2022"), ("Zeta Deneme Aktiengesellschaft", "BlackRock, Inc.", "6,45", "03.12.2026"), ("Zeta AG", "Yanlış", "50,00", "03.12.2026"))
        xs, _ = Y.ortaklar(inst.get("INT:ZSD.DE"), None)
        self.assertEqual([(o.kim, o.top, o.d, o.ayni) for o in xs], [("Dr. Eva Muster", 26.4, 20220621, ["Zeta Stiftung"]), ("BlackRock, Inc.", 6.45, 20261203, [])])
        o = fn.run("ORT", {"s": "INT:ZSD.DE"})
        self.assertIn("En büyüğü Dr. Eva Muster: %26,4, 21 Haz 2022 bildirimi", metin(o["blocks"]))
        self.assertNotIn("32,", metin(o["blocks"]))

    def test_ad_guvenli_degilse_yazilmaz(self):
        """Tabloda hisse kodu yok: ad birebir tutmazsa ya da iki ayrı şirkete uyuyorsa hiçbir şey gösterilmez."""
        self.ortak(("Zeta Deneme Holding AG", "Kişi", "30,00", "03.12.2026"))
        self.assertIsNone(Y.ortaklar(inst.get("INT:ZSD.DE"), None))
        self.assertIn("bu adla bulunamadı", fn.run("ORT", {"s": "INT:ZSD.DE"})["error"]["msg"])
        mdb.ex("INSERT INTO inst(sym,kind,code,name,ccy,grp,active,isin,meta,fold) VALUES('INT:QQQ.DE','INT','QQQ.DE','Ikiz AG','EUR','DE',1,'DE000ZZZ0034','{}','zsah qqq')")
        inst.clear()
        self.ortak(("Ikiz AG", "Kişi", "30,00", "03.12.2026"))
        self.assertIsNone(Y.ortaklar(inst.get("INT:ZSE.DE"), None))
        mdb.ex("UPDATE inst SET code='ZSE3.DE', sym='INT:ZSE3.DE' WHERE sym='INT:QQQ.DE'")                         # aynı şirketin öteki pay sınıfı
        inst.clear()
        self.assertEqual(len(Y.ortaklar(inst.get("INT:ZSE.DE"), None)[0]), 1)

    def test_yonetici(self):
        """Aynı gün parça parça alış tek satır; borsa dışında, piyasadan uzak fiyatla devir alış sayılmaz."""
        x = lambda d, kim, k, q, p, borsada=True, g="yonetim": [d, d, DE, "Zeta", kim, g, k, q, p, q * p, "EUR", borsada]
        cache.write("sahip:av:" + DE, [x(20261210, "Muster, Eva", "P", 100, 50), x(20261210, "Muster, Eva", "P", 100, 52), x(20261211, "Kaya, Can", "P", 100, 1.0, False), x(20261211, "Zeta Beteiligungs GmbH", "P", 10, 50, True, "yakin")], "BaFin")
        with mock.patch.object(yurtdisi, "closes", return_value=([20261210, 20261211, 20261223], [50.0, 50.0, 55.0])):
            k = Y.yonetici(inst.get("INT:ZSD.DE"), None)
            self.assertEqual([(v.x.kim, v.x.k, v.x.q, v.t) for v in k.V if v.x.yon], [("Can Kaya", "D", 100, 100.0), ("Eva Muster", "P", 200, 10200.0)])
            self.assertAlmostEqual(next(v.simdi for v in k.V if v.x.kim == "Eva Muster"), 10.0)
            self.assertEqual((k.birim, I.say(k.V, 20260901).alan, I.say(k.V, 20260901, yon=False).alan), ("€", 1, 1))
            o = fn.run("ICR", {"s": "INT:ZSD.DE"})
            z = sahip.yonetici(inst.get("INT:ZSD.DE"))
        self.assertIn("Son 3 ayda 1 yönetici borsadan kendi parasıyla 10,2 bin € değerinde hisse aldı; satan yok.", metin(o["blocks"]))
        self.assertEqual((z["yon"], z["cmd"]), (0, "INT:ZSD.DE ICR"))


class Ekranlar(Kurulu):
    def test_cikmaz_yok(self):
        """Verisi olmayan ülkenin hissesi: neden olmadığı ve nerede olduğu yazar; o hissede sekme çıkmaz."""
        for kod, uy in (("ICR", F.icr_var), ("ORT", F.ort_var), ("ACS", F.acs_var)):
            e = fn.run(kod, {"s": "INT:ZSJ.T"})["error"]
            self.assertIn("Japonya", e["msg"])
            self.assertIn(f"`{kod} m=US`", e["hint"])
            self.assertNotIn("yalnız", (e["msg"] + e["hint"]).lower())
            self.assertFalse(uy(inst.get("INT:ZSJ.T")))
            self.assertIs(fn.REG[kod].uygun, uy)
            self.assertFalse(fn.REG[kod].only)

    def test_borsa_fonu(self):
        mdb.ex("UPDATE inst SET grp='ETF' WHERE sym='US:ZSB'")
        inst.clear()
        self.assertIn("borsa fonu", fn.run("ICR", {"s": "US:ZSB"})["error"]["msg"])
        self.assertFalse(F.icr_var(inst.get("US:ZSB")))

    def test_ingiltere_programla_okunmaz(self):
        """Kurum otomatik erişimi yasaklar: istek gitmez, sayfasının bağlantısı verilir."""
        o = fn.run("ACS", {"s": "INT:ZSL.L"})
        self.assertIn("www.fca.org.uk", metin(o["blocks"]))
        kod = "\n".join(p.read_text(encoding="utf-8") for p in (paths.ROOT / "bt" / "sources").glob("*.py"))
        self.assertIsNone(re.search(r"fetch\([^)]*fca", kod))

    def test_ozet_aga_cikmaz(self):
        """Şirket sayfası her açılışta bunu çağırır: yalnız eldekinden konuşur, arkada iş de başlatmaz."""
        with mock.patch.object(req, "run", side_effect=AssertionError("iş başladı")), mock.patch.object(cache, "get", side_effect=AssertionError("ağa çıkabilir")):
            for s in ("US:ZSA", "INT:ZSD.DE", "INT:ZSF.PA", "INT:ZSJ.T", "INT:ZSL.L"):
                self.assertEqual(sahip.ozet(inst.get(s)), [], s)

    def test_ozet_sozlesmesi(self):
        cache.write("sahip:aciga:FR", {"gun": 20261222, "x": {FR: {"ad": "ZETA", "k": [["Fon", 6.0, 20261201]], "s": [[20260901, 6.0]]}}}, "AMF")
        x, = sahip.ozet(inst.get("INT:ZSF.PA"))
        self.assertEqual((x["ton"], x["yon"], x["cmd"]), ("bad", -1, "INT:ZSF.PA ACS"))
        self.assertTrue(x["s"].endswith("."))


if __name__ == "__main__":
    unittest.main()
