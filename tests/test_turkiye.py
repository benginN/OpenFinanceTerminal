"""Borsa İstanbul'a özgü ekranların verisi: ödünç pay piyasası (ACS), halka arz hattı (HARZ), aylık nabız (NABIZ).
Ağa çıkmaz; kaynak yanıtları kaynağınkinin biçimindeki küçük uydurma örneklerdir, beklenen sayılar elle bulunmuştur."""
import io
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, errors, tr
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.jobs import turkiye as J
from bt.model import arz as A
from bt.model import banka as B
from bt.model import kart as K
from bt.model import nabiz as N
from bt.model import odunc as O
from bt.sources import spk
from bt.sources import takasbank as T

db.init()
fn.load_all()
from bt.fn import _banka as FB       # noqa: E402
from bt.fn import _arz as FA         # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)
from bt.fn import _odunc as F        # noqa: E402
from bt.fn import nabiz as FN        # noqa: E402


def xlsx(satirlar):
    """Tek sayfalık küçük Excel dosyası: metin paylaşılan dizgide, sayı hücrede, None boş."""
    diz, h = [], lambda i: chr(65 + i)
    s = ""
    for r, x in enumerate(satirlar, 1):
        s += f'<row r="{r}">'
        for i, v in enumerate(x):
            if v is None:
                continue
            if isinstance(v, str):
                diz.append(v)
                s += f'<c r="{h(i)}{r}" t="s"><v>{len(diz) - 1}</v></c>'
            else:
                s += f'<c r="{h(i)}{r}"><v>{v}</v></c>'
        s += "</row>"
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns}><sheets><sheet name="Sayfa" sheetId="1"/></sheets></workbook>')
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{x}</t></si>" for x in diz) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{s}</sheetData></worksheet>")
    return b.getvalue()


BAS = ["İşlem Tarihi", "Valör", "Gün Sayısı", "Kıymet Grubu", "Kıymet Kodu", "Grup", "Min. Oran", "Max. Oran", "Ort. Oran", "Adet", "Piyasa Değeri(TL)", "Piyasa Değeri(USD)", "Sözleşme Sayısı"]


def gunluk(*x, bas=BAS):
    """x: (gün, vade günü, kod, en az, en çok, ortalama, adet, TL, sözleşme)"""
    return xlsx([bas] + [[d, d, n, "BIST-30", k, "E", lo, hi, o, q, v, v / 50, s] for d, n, k, lo, hi, o, q, v, s in x] + [[], [None] * 8 + ["TOPLAM", 1.0, 2.0, 0.1, 3.0]])


class Ctx:
    later = None

    def step(self, a, b, n=""):
        pass

    def sleep(self, s):
        pass

    def again(self, s):
        self.later = s


class OduncKaynak(unittest.TestCase):
    def test_gunluk(self):
        """Bir hissenin değişik vadeli iki satırı tutarla ağırlıklı tek satır olur; dipteki toplam girmez."""
        v = T.gunluk_oku(gunluk(("24.12.2026", 1.0, "AAA", 8.0, 12.5, 11.0, 100.0, 3000.0, 2.0), ("24.12.2026", 3.0, "AAA", 5.0, 5.0, 5.0, 50.0, 1000.0, 1.0), ("23.12.2026", 1.0, "BBB", 2.9, 3.0, 2.95, 10.0, 500.0, 4.0)))
        self.assertEqual(v, [("BBB", 20261223, 2.95, 2.9, 3.0, 10.0, 500.0, 4), ("AAA", 20261224, 9.5, 5.0, 12.5, 150.0, 4000.0, 3)])

    def test_sutun_adiyla(self):
        """Sütunların sırası değişse de okunur; beklenen sütun yoksa sessizce boş dönmez."""
        b = xlsx([["Kıymet Kodu", "Adet", "Vade", "Piyasa Değeri", "Kıymet Grubu"], ["AAA", 5.0, "28.12.2026", 50.0, "E"], ["AAA", 7.0, "18.01.2027", 70.0, "E"], ["BBB", 1.0, "28.12.2026", 9.0, "E"], []])
        self.assertEqual(T.acik_oku(b), [("AAA", 12.0, 120.0), ("BBB", 1.0, 9.0)])
        for f, x in ((T.acik_oku, xlsx([["Kod", "Adet"], ["AAA", 5.0]])), (T.gunluk_oku, gunluk(bas=BAS[:8] + ["Oran"] + BAS[9:])), (T.gunluk_oku, b"<html>hata</html>")):
            with self.assertRaises(FetchError) as e:
                f(x)
            self.assertEqual(e.exception.kind, errors.CONTRACT)

    def test_bozuk_oran(self):
        with self.assertRaises(FetchError):
            T.gunluk_oku(gunluk(("24.12.2026", 1.0, "AAA", 8.0, 9.0, 11.0, 100.0, 3000.0, 2.0)))

    def test_bos_yanit(self):
        """Kaydı olmayan günde kaynak boş gövde gönderir: hata değil, boş liste."""
        with mock.patch.object(T, "fetch", return_value=SimpleNamespace(body=b"")):
            self.assertEqual(T.acik(20261227), [])

    def test_istenmeyen_gun(self):
        with mock.patch.object(T, "fetch", return_value=SimpleNamespace(body=gunluk(("20.12.2026", 1.0, "AAA", 3.0, 3.0, 3.0, 1.0, 3.0, 1.0)))):
            with self.assertRaises(FetchError):
                T.gunluk(20261224, 20261225)


class OduncIs(unittest.TestCase):
    GUN = [20261221, 20261222, 20261223, 20261224, 20261225]

    def setUp(self):
        for q in ("DELETE FROM odunc", "DELETE FROM files WHERE src IN ('odunc','acik')"):
            mdb.ex(q)
            self.addCleanup(mdb.ex, q)
        self.istek = []

    def kos(self, piyasa=None, bos=(), an="2026-12-27T14:00"):
        def oran(a, b):
            self.istek.append((a, b))
            return [("AAA", d, 4.0, 3.0, 5.0, 10.0, 100.0, 1) for d in self.GUN if a <= d <= b and d not in bos]

        def acik(d):
            self.istek.append(d)
            return [] if d in bos else [("AAA", 7.0, 70.0)]
        m = piyasa or [[d, 1.0, 2.0, 3.0, 40] for d in self.GUN]
        t = tr.to_date(int(an[:10].replace("-", "")))
        c = Ctx()
        with mock.patch.object(J.hisse, "short_market", return_value=m), mock.patch.object(J.takasbank, "gunluk", oran), mock.patch.object(J.takasbank, "acik", acik), \
                mock.patch.object(cal, "date", return_value=t), mock.patch.object(cal, "today", return_value=tr.ymd(t)):
            return J.odunc(c), c

    def test_yalniz_acik_gunler(self):
        """Açığa satışın olmadığı günler istenmez: kaynak o isteği yanıtsız bekletiyor. En yeni günden geriye gidilir."""
        self.kos([[d, 1.0, 2.0, 3.0, 0 if d < 20261223 else 40] for d in self.GUN])
        self.assertEqual(self.istek, [(20261223, 20261225), 20261225, 20261224, 20261223])
        self.assertEqual(mdb.tuples("SELECT code,d,oran,adet,acik,acik_tl FROM odunc ORDER BY d")[-1], ("AAA", 20261225, 4.0, 10.0, 7.0, 70.0))

    def test_ikinci_tur_istemez(self):
        self.kos()
        n = len(self.istek)
        self.assertEqual(self.kos()[0], "güncel")
        self.assertEqual(len(self.istek), n)

    def test_kendi_gununde_alinan_ertesi_gun_yeniden(self):
        """O akşam alınan dosya ertesi gün bir kez daha okunur."""
        self.kos()
        mdb.ex("UPDATE files SET fetched=? WHERE src IN ('odunc','acik') AND d=20261225", time.mktime((2026, 12, 25, 20, 0, 0, 0, 0, -1)))
        self.istek.clear()
        self.kos()
        self.assertEqual(self.istek, [(20261225, 20261225), 20261225])

    def test_yayimlanmamis_gun(self):
        """Boş gelen yakın gün kapatılmaz, sonraki turda yeniden sorulur; eskisi bir daha sorulmaz."""
        self.kos(bos=(20261225, 20261221), an="2026-12-27")
        self.assertEqual(mdb.tuples("SELECT d,status FROM files WHERE src='acik' AND d IN (20261221,20261225)"), [(20261221, "yok")])
        self.istek.clear()
        self.kos()
        self.assertEqual(self.istek, [(20261225, 20261225), 20261225])

    def test_parca_parca(self):
        """Bir turda sınırlı sayıda gün; kalan için iş yeniden sıraya girer."""
        with mock.patch.object(J, "ODUNC_TUR", 2):
            r, c = self.kos()
        self.assertEqual([x for x in self.istek if isinstance(x, int)], [20261225, 20261224])
        self.assertTrue(c.later)
        self.assertIn("3 gün kaldı", r)


class OduncHesap(unittest.TestCase):
    GUN = [20261216, 20261217, 20261218, 20261221, 20261222, 20261223, 20261224, 20261225]

    def setUp(self):
        self.addCleanup(O._son.clear)
        self.addCleanup(mdb.ex, "DELETE FROM odunc")
        self.addCleanup(mdb.ex, "DELETE FROM files WHERE src IN ('odunc','acik')")
        mdb.ex("DELETE FROM odunc")
        O._son.clear()
        hisseler = {"PHL": [9.0, 9.0, 10.0, 9.0, 9.0, 9.0, 9.0, 12.0], "UST": [5.0] * 8, "UCZ": [2.9] * 8}
        hisseler.update({f"X{i}": [3.0] * 8 for i in range(7)})
        mdb.many("INSERT INTO odunc(code,d,oran,lo,hi,adet,tutar,n) VALUES(?,?,?,?,?,?,?,1)", [(k, d, o, o, o, 100.0, 1000.0) for k, v in hisseler.items() for d, o in zip(self.GUN, v)])
        mdb.many("UPDATE odunc SET acik=?,acik_tl=? WHERE code=? AND d=?", [(q, q * 10, "PHL", d) for d, q in zip(self.GUN, [500.0, 500.0, 800.0, 0, 900.0, 900.0, 900.0, 1000.0])])
        mdb.many("INSERT INTO files(src,d,status,rows,fetched) VALUES(?,?,'ok',1,?)", [(s, d, 1.0) for s in ("odunc", "acik") for d in self.GUN])
        self.q = {"PHL": {"px": 10.0, "extra": {"free_shares": 10000.0}}, "UST": {"extra": {"free_shares": 10000.0}}}
        for p in (mock.patch.object(O.quotes, "market", lambda: self.q), mock.patch.object(O.market, "snap", lambda live=False: (20261225, {"PHL": {"val20": 5000.0, "c": 10.0}, "UST": {"val20": 5000.0, "c": 10.0}}))):
            p.start()
            self.addCleanup(p.stop)

    def test_ozet(self):
        x = O.ozet("PHL")
        self.assertEqual((x["oran"], x["olagan"], x["kat"], x["yer"], x["oran0"]), (12.0, 3.0, 4.0, "pahali", 10.0))        # bir hafta: beş seans önce, 18 Aralık
        self.assertEqual((x["acik"], x["dol"], x["gun"], x["deg"], x["fark"]), (1000.0, 10.0, 2.0, 25.0, 2000.0))
        self.assertEqual([O.ozet(k)["yer"] for k in ("UST", "UCZ", "X1")], ["ustu", "olagan", "olagan"])
        self.assertIsNone(O.ozet("YOK"))

    def test_listede_olmayan_sifir_dosyasi_olmayan_bilinmiyor(self):
        P = O.piyasa()
        self.assertEqual(P.acik("UST", 20261225), (0.0, 0.0))
        self.assertEqual(P.acik("PHL", 20261220), (None, None))
        self.assertEqual(P.top[20261225][:2], [10000.0, 1])

    def test_eski_oran_bugunun_maliyeti_sayilmaz(self):
        mdb.ex("DELETE FROM odunc WHERE code='UST' AND d>20261216")
        mdb.many("INSERT INTO files(src,d,status,rows,fetched) VALUES('odunc',?,'ok',1,2.0)", [(20261228,)])
        self.assertIsNone(O.ozet("UST")["oran"])
        self.assertIn("en son 16 Ara 2026 günü yılda %5,0 idi", F.maliyet(O.ozet("UST")))

    def test_cumleler(self):
        """Eşikler: olağan oranın iki katı pahalı, 1,3 katı biraz üstü; dolaşımın %5'i ya da üç günlük hacim çok."""
        self.assertEqual([O.yer(o, 3.0) for o in (6.0, 5.99, 3.91, 3.89, None)], ["pahali", "ustu", "ustu", "olagan", ""])
        self.assertEqual(F.maliyet(O.ozet("PHL")), "PHL payını açığa satmak için ödünç almak yılda %12,0 tutuyor; olağan oran %3,0. Ödünç verilecek pay az ya da açığa satmak isteyen çok.")
        self.assertEqual(F.maliyet(O.ozet("UST")), "UST payını açığa satmak için ödünç almak yılda %5,0 tutuyor; olağan oran olan %3,0 düzeyinin biraz üstünde.")
        self.assertEqual(F.maliyet(O.ozet("UCZ")), "UCZ payını açığa satmak için ödünç almak yılda %2,9 tutuyor; olağan oran %3,0. Ödünç bulmakta darlık görünmüyor.")
        b = lambda **k: F.buyukluk(dict({"acik": 1.0, "dol": 1.0, "gun": 0.5}, **k))
        self.assertTrue(b().endswith("bir günlük işlem hacminden azını ister."))
        self.assertTrue(b(gun=1.0).endswith("1,0 günlük işlem hacmi ister."))
        self.assertIn("Bu çok", b(dol=5.0))
        self.assertIn("Bu çok", b(gun=3.0))
        self.assertEqual(b(acik=0.0), "Takasbank'ta geri verilmemiş ödünç payı yok.")
        self.assertEqual(b(dol=None), "")
        self.assertIn("%0,042", b(dol=0.0421))

    def test_sonra(self):
        """Hisse, bandındaki günlerin ortalamasıyla bir kez sayılır; getiri BIST 100'e göredir."""
        n = 30
        gun = [20261100 + i for i in range(1, 31)]
        p = SimpleNamespace(days=gun, T={"AAA": [100.0] * 15 + [90.0] * 15, "BBB": [100.0] * n}, C={})
        P = SimpleNamespace(S={"AAA": {gun[12]: O.Satir(20.0, 0, 0, 0, 1e6, 1, None, None), gun[13]: O.Satir(20.0, 0, 0, 0, 1e6, 1, None, None)}, "BBB": {gun[12]: O.Satir(3.0, 0, 0, 0, 1e6, 1, None, None)}}, olagan={g: 3.0 for g in gun})
        with mock.patch.object(O.market, "panel", return_value=p), mock.patch.object(O.market, "bench_col", return_value=[50.0] * n):
            v = {q["lo"]: q for q in O.sonra(P)}
            z = O.zirve(P)
        self.assertEqual((v[10]["hisse"], v[10]["k"], v[10]["geri"], round(v[10]["sonra"], 6)), (1, 2, 1, -10.0))
        self.assertEqual((v[0]["hisse"], v[0]["geri"], v[0]["sonra"]), (1, 0, 0.0))
        self.assertEqual([(x["code"], x["oran"], x["sonra"]) for x in z], [("AAA", 20.0, None)])          # olağanın altı katı; 20 seans dolmamış


def spk_sayfa(satir, gun="17 Ağustos 2026"):
    return (f'<div class="tarih">{gun}</div><table><tr><td> </td><td><strong>Şirketler</strong></td><td>Başvuru Tarihi</td></tr>'
            + "".join(f"<tr><td>{n}</td><td>{ad}</td><td>{g}</td></tr>" for n, ad, g in satir) + "</table>")


class HalkaArz(unittest.TestCase):
    BUGUN = 20261227

    def setUp(self):
        mdb.ex("DELETE FROM kap")
        mdb.ex("DELETE FROM kv WHERE k=?", A.LISTE)
        self.i = 100

    def belge(self, d, konu, ozet, kim="X YATIRIM MENKUL DEĞERLER A.Ş.", kod="XYZ"):
        self.i += 1
        mdb.ex("INSERT INTO kap(idx,ts,d,title,subject,summary,codes,fold) VALUES(?,?,?,?,?,?,?,?)", self.i, f"{tr.iso(d)} 18:00:00", d, kim, konu, ozet, kod, tr.fold(f"{kim} {konu} {ozet} {kod}"))
        return self.i

    def liste(self, *x, gun=20260817, bugun=BUGUN):
        cache.write(A.LISTE, A.birlestir(None, gun, x, bugun), "SPK")

    def borsa(self, *x):
        return [{"code": k, "raw": k + ek, "name": ad, "d": d} for k, ek, ad, d in x]

    def test_liste_oku(self):
        g, v = spk.liste_oku(spk_sayfa([(1, "Bir Kablo  Sanayi A.Ş.", "17.10.2023"), (2, "İki Çelik A.Ş.", "05.01.2026")]))
        self.assertEqual((g, v), (20260817, [("Bir Kablo Sanayi A.Ş.", 20231017), ("İki Çelik A.Ş.", 20260105)]))
        self.assertIsNone(spk.liste_oku(spk_sayfa([(1, "Bir A.Ş.", "17.10.2023")], ""))[0])

    def test_eksik_okunan_liste(self):
        """Son numara satır sayısını tutmuyorsa bir satır atlanmıştır; eksik liste sessizce kabul edilmez."""
        for t in (spk_sayfa([(1, "Bir A.Ş.", "17.10.2023"), (3, "Üç A.Ş.", "05.01.2026")]), "<p>bakım</p>"):
            with self.assertRaises(FetchError) as e:
                spk.liste_oku(t)
            self.assertEqual(e.exception.kind, errors.CONTRACT)

    def test_listeden_cikan_silinmez(self):
        a = A.birlestir(None, 20260801, [("Bir A.Ş.", 20250101), ("İki A.Ş.", 20250201)], 20260801)
        b = A.birlestir(a, 20260901, [("İki A.Ş.", 20250201)], 20260901)
        self.assertEqual([(x[0], x[2], x[3]) for x in b["v"]], [("Bir A.Ş.", 20260801, 20260801), ("İki A.Ş.", 20260801, 20260901)])

    def test_anahtar(self):
        self.assertNotEqual(A.anahtar("Türker Yenilenebilir Enerji Yatırımları A.Ş."), A.anahtar("TURKER VANGOLU ENERJI YATIRIM A.S."))
        self.assertEqual(A.anahtar("İntetra Teknoloji ve Bilişim Hizmetleri A.Ş."), A.anahtar("INTETRA TEKNOLOJI VE BILISIM HIZMETLERI A.S."))
        self.assertEqual(A.anahtar("Hür Çelik Sanayi ve Dış ticaret A.Ş."), ("hur", "celik"))

    def test_asamalar(self):
        """Belgeyi aracı kurum yayımlar: şirket özetten bulunur, aracının kendi adı şirket sanılmaz."""
        self.liste(("Bir Kablo Sanayi A.Ş.", 20250627), ("İki Çelik A.Ş.", 20260627), ("Üç Banka A.Ş.", 20260407), ("X Yatırım Menkul Değerler A.Ş.", 20260515), ("Dört Gıda A.Ş.", 20250101))
        self.belge(20260407, "İzahname (SPK Onayına Sunulan)", "Taslak İzahname-Bölüm 1", "ÜÇ BANKA A.Ş.", "UCB")
        fiyat = self.belge(20260901, "Fiyat Tespit Raporu", "Dört Gıda A.Ş.'nin Fiyat Tespit Raporu")
        self.belge(20260901, "Tasarruf Sahiplerine Satış Duyurusu", "Dört Gıda A.Ş. Tasarruf Sahiplerine Satış Duyurusu")
        sonuc = self.belge(20260908, "Özel Durum Açıklaması", "DORTG Halka Arz Sonuçları")
        self.belge(20260801, "Fiyat Tespit Raporu", "Beş Beton Anonim Şirketi Fiyat Tespit Raporu")
        self.belge(20261220, "Tasarruf Sahiplerine Satış Duyurusu", "Altı Enerji A.Ş. Paylarının Halka Arzına İlişkin Tasarruf Sahiplerine Satış Duyurusu")
        self.belge(20261201, "Tasarruf Sahiplerine Satış Duyurusu", "Tasarruf Sahiplerine Satış Duyurusu", "ESKİ HOLDİNG A.Ş.", "ESKIH")          # borsadaki şirketin bedellisi: halka arz değil
        H = A.hat(self.borsa(("DORTG", ".E", "DORT GIDA A.S.", 20260914), ("FONX", ".F", "FON A.S.", 20261201), ("ESKIH", ".E", "ESKI HOLDING A.S.", 20100101)), self.BUGUN)
        self.assertEqual([(x["ad"], x["asama"]) for x in H["sira"]], [("Bir Kablo Sanayi A.Ş.", "basvuru"), ("Üç Banka A.Ş.", "taslak"), ("X Yatırım Menkul Değerler A.Ş.", "basvuru"), ("İki Çelik A.Ş.", "basvuru")])
        self.assertEqual([(x["ad"], x["asama"], x["gecen"]) for x in H["yolda"]], [("Altı Enerji A.Ş.", "onay", 7), ("Beş Beton Anonim Şirketi", "takildi", 148)])
        g = H["gelen"]
        self.assertEqual([(x["kod"], x["ad"], x["onay"], x["sonuc"], x["sure"], x["top"]) for x in g], [("DORTG", "Dört Gıda A.Ş.", (20260901, fiyat), (20260908, sonuc), 13, 621)])
        self.assertEqual((H["ara"], H["bekleme"], H["hiz"]), (104, 245.0, None))                 # 264 ve 226 günün ortası
        self.assertEqual(dict(H["ay"])[202609], 1)
        self.assertEqual((len(H["ay"]), H["ay"][-1]), (24, (202612, 0)))

    def test_liste_yoksa(self):
        self.assertIsNone(A.hat([], self.BUGUN))

    def test_cumle(self):
        H = {"sira": [{}] * 117, "bekleme": 431, "gelen": [{}] * 36, "ara": 101, "hiz": 3.08}
        self.assertEqual(FA.cumle(H), "Halka arz için 117 şirket SPK'da sıra bekliyor; yarısı 14 ay ya da daha uzun süredir bekliyor. Son bir yılda borsaya 36 hisse geldi; bu hızla sıranın erimesi 39 ay sürer. "
                                      "Üstelik 101 gündür yeni hisse gelmiyor; ondan önceki bir yılda ayda ortalama 3 hisse gelmişti.")
        self.assertNotIn("Üstelik", FA.cumle(dict(H, ara=45)))
        self.assertEqual(FA.cumle(dict(H, sira=[{}] * 4, ara=3)), "")

    def test_sonradan_duyurulan(self):
        self.belge(20261112, "Özel Durum Açıklaması", "Yedi Girişim A.Ş. Halka Arz Başvurusu Hakkında", "ANA HOLDİNG A.Ş.", "ANAHO")
        self.belge(20261113, "Özel Durum Açıklaması", "Halka Arzdan Elde Edilmiş Fonun Kullanım Yeri Değişikliği İçin SPK'ya İzin Başvurusu", "ANA HOLDİNG A.Ş.", "ANAHO")
        self.belge(20260810, "Özel Durum Açıklaması", "Sekiz A.Ş. Halka Arz Başvurusu", "ANA HOLDİNG A.Ş.", "ANAHO")
        self.assertEqual([(x["ts"], x["codes"]) for x in A.duyuru(20260817)], [("2026-11-12 18:00:00", "ANAHO")])


class NabizOku(unittest.TestCase):
    """Dört biçim; örneklerin sayıları uydurma, dizilişleri kaynaktaki gibi."""
    YOLCU = (N.Olcu("yolcu", "Yolcu", "yolcu sayısı", "kişi", "tablo", r"^yolcu sayisi", 1e6), N.Olcu("doluluk", "Doluluk", "doluluk", "%", "tablo", r"^yolcu doluluk"), N.Olcu("dis", "Dış hat", "dış hat", "kişi", "tablo", r"^yurt disi$>^yolcu sayisi", 1e6))

    def test_ay_bul(self):
        for metin, d, ay in (("Kasım 2026 Trafik Sonuçları", 20261208, 202611), ("2026 yılı Kasım ayı trafik verileri", 20261210, 202611), ("01.01.2026 - 30.11.2026 dönemi", 20261207, 202611), ("11.2026 Dönemi", 20261207, 202611),
                             ("2025 yılı Ocak-Aralık dönemi", 20260108, 202512), ("01 Kasım 2026 – 30 Kasım 2026; 01 Aralık 2026 tarihine kadar", 20261201, 202611), ("Aralık 2026 beklentimiz", 20261208, None), ("2024 Kasım", 20261208, None)):
            self.assertEqual(N.ay_bul(metin, d), ay, metin)

    def test_tablo_baslikla(self):
        """Ay ile yılbaşından bu yana toplam ayrı sayfalarda: hangisi olduğunu başlık söyler. İlk satır toplamdır, “yurt dışı” başlığının altındaki ayrı ölçüdür."""
        v = [["KASIM 2026 TRAFİK"], ["TOPLAM"], ["2025", "2026", "Değişim (%)"], ["Yolcu Doluluk Oranı (%)", "%80,5", "%82,0", "1,4 pt"], ["Yolcu Sayısı (milyon)", "5,0", "4,8", "-%3,1"], ["YURT DIŞI"], ["Yolcu Sayısı (milyon)", "3,0", "3,3", "%9,0"],
             ["OCAK - KASIM 2026 TRAFİK"], ["TOPLAM"], ["Yolcu Sayısı (milyon)", "50,0", "53,0", "%6,0"], ["YURT DIŞI"], ["Yolcu Sayısı (milyon)", "30,0", "33,0", "%10,0"]]
        x = N.tablo(v, self.YOLCU, 202611)
        self.assertEqual(x["yolcu"], N.Deger(4.8e6, 5e6, -3.1, 53e6, 50e6, 6.0))
        self.assertEqual(x["dis"], N.Deger(3.3e6, 3e6, 9.0, 33e6, 30e6, 10.0))
        self.assertEqual(x["doluluk"][:4], (82.0, 80.5, 1.4, None))

    def test_tablo_tek_satirda(self):
        """Ay ve toplam aynı satırda; sütunlardan önce bu yıl geliyor, sayılar İngilizce yazılmış, iki sayı tek hücreye düşmüş."""
        o = (N.Olcu("yolcu", "Yolcu", "", "kişi", "tablo", r"^misafir", 1e6), N.Olcu("konma", "Konma", "", "adet", "tablo", r"^konma"))
        x = N.tablo([["Misafir sayısı, mn", "3.30", "3.00", "10%", "33.00", "30.00", "10%"], ["Konma", "2,100", "2,000", "5%", "21,000 20,000", "5%"]], o, 202611)
        self.assertEqual((x["yolcu"], x["konma"]), (N.Deger(3.3e6, 3e6, 10.0, 33e6, 30e6, 10.0), N.Deger(2100.0, 2000.0, 5.0, 21000.0, 20000.0, 5.0)))

    def test_tutmayan_satir_alinmaz(self):
        self.assertEqual(N.tablo([["KASIM 2026"], ["Yolcu Sayısı (milyon)", "5,0", "4,8", "%9,0"]], self.YOLCU, 202611), {})
        self.assertEqual(N.tablo([["KASIM 2026"], ["Yolcu Sayısı (milyon)", "5,0", "4,8"]], self.YOLCU, 202611), {})

    def test_birikim(self):
        self.assertEqual(N.birikim("brüt prim üretimi 1.270.000.000 TL'ye ulaşarak bir önceki yılın aynı dönemine göre %27 oranında artışla (geçen yıl aynı dönem 1.000.000.000 TL)"), N.Deger(t=1.27e9, t0=1e9, tg=27.0))
        self.assertEqual(N.birikim("hayat dalı 900.000.000 TL, hayat dışı 100.000.000,50.-TL olmak üzere toplam 1.000.000.000,50.-TL"), N.Deger(t=1000000000.5))
        self.assertEqual(N.birikim("prim üretimi 31.529.380.219,-TL'dir. Bir önceki yılın aynı dönemine göre % 1,26 oranında azalış"), N.Deger(t=31529380219.0, tg=-1.26))
        self.assertIsNone(N.birikim("1.270.000.000 TL, %40 oranında artış (geçen yıl aynı dönem 1.000.000.000 TL)"))           # üç sayı birbirini tutmuyor
        self.assertIsNone(N.birikim("prim üretimimiz artmıştır"))

    def test_cift_ve_tek(self):
        t = "Kasım 2026'da satılan toplam ürün adedi 1.100.000 iken, bu sayı Kasım 2025'te 1.000.000'dur.\n\nKasım 2026'da sona eren 11 aylık dönemde satılan toplam ürün adedi 12.000.000 iken 2025'in aynı döneminde 10.000.000'dur."
        self.assertEqual(N.cift(t, "satilan toplam urun"), N.Deger(1.1e6, 1e6, None, 12e6, 10e6, None))
        self.assertIsNone(N.cift(t, "ziyaretci"))
        self.assertEqual(N.tek("toplam 158 adet … KDV hariç toplam bedeli 188.879.770 TL'dir", r"toplam bedeli ([\d.]+) ?tl"), N.Deger(v=188879770.0))

    def test_ocak(self):
        """Ocakta yılbaşından bu yana toplam ayın kendisidir."""
        ay, x = N.coz("TURSG", "2026 Ocak Sonu\nprim üretimi 1.300.000.000 TL, %30 oranında artış (geçen yıl aynı dönem 1.000.000.000 TL)", [], 20260210)
        self.assertEqual((ay, x["prim"]), (202601, N.Deger(1.3e9, 1e9, 30.0, 1.3e9, 1e9, 30.0)))

    def test_turkce_ek_once(self):
        v = [{"name": "Investor_Bulletin.pdf", "ext": "pdf"}, {"name": "Yatırımcı_Bülteni.pdf", "ext": "pdf"}, {"name": "tablo.xlsx", "ext": "xlsx"}]
        self.assertEqual([x["name"] for x in N.ekler(v)], ["Yatırımcı_Bülteni.pdf", "Investor_Bulletin.pdf"])


class NabizIs(unittest.TestCase):
    def setUp(self):
        for t in ("nabiz", "kap", "kap_sym"):
            mdb.ex(f"DELETE FROM {t}")
        for i, (code, oz) in enumerate((("PGSUS", "Ağustos 2026 Trafik Verileri"), ("PGSUS", "Eylül 2026 Trafik Verileri"), ("PGSUS", "Ekim 2026 Trafik Verileri"), ("PGSUS", "Kasım 2026 Trafik Verileri")), 1):
            d = tr.ymd(cal.date() - J.dt.timedelta(days=130 - 30 * i))
            mdb.ex("INSERT INTO kap(idx,ts,d,summary,subject) VALUES(?,?,?,?,'Özel Durum Açıklaması')", i, f"{tr.iso(d)} 10:00:00", d, oz)
            mdb.ex("INSERT INTO kap_sym(code,idx) VALUES(?,?)", code, i)

    def kos(self, notice, pdf):
        c = Ctx()
        istek = []
        with mock.patch.object(J.kapx, "notice", side_effect=lambda i: istek.append(i) or notice(i)), mock.patch.object(J.kapx, "attachment", side_effect=lambda o: o), mock.patch.object(J.kapx, "pdf_lines", side_effect=pdf), \
                mock.patch.object(J.bus, "publish"), mock.patch.object(N, "ay_bul", side_effect=lambda m, d: 202607 + int(m.split("|")[1])), mock.patch.object(J.log, "exception"):
            return J.nabiz(c), c, istek

    @staticmethod
    def bildirim(i):
        return {"summary": f"x|{i}|", "body": [{"t": "p", "x": "Ekte"}], "files": [{"id": f"en{i}", "name": "Traffic.pdf", "ext": "pdf"}, {"id": f"tr{i}", "name": "Trafik.pdf", "ext": "pdf"}]}

    def test_ek_ve_bozuk_bildirim(self):
        """Türkçe ek önce açılır, okunamazsa öteki denenir; silinmiş bildirim de bozuk PDF de sırayı durdurmaz ve yeniden sorulmaz."""
        def notice(i):
            if i == 2:
                raise J.FetchError(J.NOTFOUND, source="KAP")
            return self.bildirim(i)

        def pdf(o, n):
            if o in ("tr3", "tr1", "en1"):
                raise ValueError("bozuk")
            return [["KASIM 2026"], ["Misafir sayısı (milyon)", "3,30", "3,00", "%10"]]
        s, c, istek = self.kos(notice, pdf)
        self.assertEqual((istek, s, c.later), ([4, 3, 2, 1], "4 bildirim okundu, 2 tanesinde sayı bulunamadı", None))
        self.assertEqual(mdb.tuples("SELECT ay,v,v0,idx FROM nabiz WHERE k='yolcu' ORDER BY ay"), [(202610, 3.3e6, 3e6, 3), (202611, 3.3e6, 3e6, 4)])
        self.assertEqual(self.kos(notice, pdf)[0], "yeni bildirim yok")

    def test_kaynak_dur_derse(self):
        """Kaynak istek sınırı koyarsa okunan saklanır, iş durur ve bir saat sonra kaldığı yerden sürer."""
        def notice(i):
            if i < 4:
                raise J.FetchError(errors.RATE, source="KAP")
            return self.bildirim(i)
        s, c, istek = self.kos(notice, lambda o, n: [["KASIM 2026"], ["Misafir sayısı (milyon)", "3,30", "3,00", "%10"]])
        self.assertEqual((istek, c.later), ([4, 3], 3600))
        self.assertIn("3 bildirim kaldı. Durdu: KAP", s)
        self.assertEqual([x[1] for x in N.bekleyen(20200101)], [3, 2, 1])


class NabizHesap(unittest.TestCase):
    def setUp(self):
        for t in ("nabiz", "kap", "kap_sym"):
            mdb.ex(f"DELETE FROM {t}")

    def yaz(self, code, k, **ay):
        for a, x in ay.items():
            N.sakla(code, int(a[1:]) * 10, int(a[1:]), {k: N.Deger(**x)})

    def test_toplamdan_ay(self):
        """Yalnız toplam bildiren şirkette ay iki toplamın farkıdır; önceki ayın toplamı yoksa ay da yoktur."""
        self.yaz("TURSG", "prim", a202609=dict(t=900000001.0, t0=800000001.0, tg=12.5), a202610=dict(t=1000000002.0, t0=880000002.0, tg=13.6), a202611=dict(t=1120000003.0, t0=960000003.0, tg=16.7))
        s = N.seri("TURSG", "prim")
        self.assertEqual([(x.ay, x.v, x.v0, round(x.g, 2)) for x in s], [(202610, 100000001.0, 80000001.0, 25.0), (202611, 120000001.0, 80000001.0, 50.0)])
        self.assertAlmostEqual(N.donem(s, [202610, 202611])["g"], 37.5, 5)
        self.assertIsNone(N.donem(s, [202609, 202610]))

    def test_yazilan_yuzde_kabaysa_degisim_yazilmaz(self):
        """Geçen yılın sayısı yalnız “%40” yuvarlamasından bulunuyorsa ayın değişimi belirsizdir: ay görünür, yüzdesi yazılmaz."""
        self.yaz("AGESA", "prim", a202610=dict(t=27.272e9, tg=40.0), a202611=dict(t=30.256e9, tg=40.0))
        x = N.ozet("AGESA")
        self.assertEqual((x["ay"], round(x["v"] / 1e9, 3), x["g"], x["tg"]), (202611, 2.984, None, 40.0))
        self.assertGreater(x["s"][-1].pay, N.KESIN)

    def test_yuvarlanmis_sayida_bildirilen_yuzde(self):
        """7,4 → 7,2 milyon −%2,7 görünür; şirketin yazdığı −%3,1 daha incedir. Tam sayıda ise tam sayıya yuvarlanmış yüzde değil bizim hesabımız."""
        self.assertEqual(N._oran(7.2e6, 7.4e6, -3.1)[0], -3.1)
        self.assertAlmostEqual(N._oran(7206012.0, 7301798.0, -1.0)[0], -1.3118, 3)

    def test_gecen_yil_arsivden(self):
        self.yaz("GLYHO", "yolcu", a202511=dict(v=2000001.0), a202611=dict(v=2200001.0))
        x = N.ozet("GLYHO")
        self.assertEqual((x["v0"], round(x["g"], 2)), (2000001.0, 10.0))

    def test_duzeltme_kazanir(self):
        for idx, v in ((20, 5.0), (10, 9.0)):
            N.sakla("KZBGY", idx, 202611, {"adet": N.Deger(v=v)})
        self.assertEqual(N.seri("KZBGY", "adet")[-1].v, 5.0)

    def test_bekleyen(self):
        """Okunan bildirim yeniden istenmez, sayı bulunamasa da; konu dışı bildirim hiç istenmez."""
        for i, oz in ((1, "Ekim 2026 Trafik Sonuçları"), (2, "Kasım 2026 Trafik Sonuçları"), (3, "Uçak alımı")):
            mdb.ex("INSERT INTO kap(idx,ts,d,summary,subject) VALUES(?,?,?,?,'Özel Durum Açıklaması')", i, f"2026-12-0{i} 10:00:00", 20261200 + i, oz)
            mdb.ex("INSERT INTO kap_sym(code,idx) VALUES('THYAO',?)", i)
        self.assertEqual([x[1] for x in N.bekleyen(20261201)], [2, 1])
        N.sakla("THYAO", 2, None, {})
        self.assertEqual([x[1] for x in N.bekleyen(20261201)], [1])

    def test_ceyrek(self):
        self.assertEqual([N.ceyrek(a) for a in (202601, 202603, 202604, 202612)], [202603, 202603, 202606, 202612])
        self.assertEqual((N.ceyrek_aylari(202612, 202611), N._once(202601), N._once(202603, 3)), ([202610, 202611], 202512, 202512))

    def test_cumle(self):
        o = N.SIRKET["THYAO"][1][0]
        x = {"olcu": o, "ay": 202611, "v": 7.2e6, "g": -3.1, "gercek": None, "tg": 3.9, "t": 88.7e6, "tgercek": None, "qg": -1.8, "q0g": 4.6, "p": 202612, "p0": 202609, "aylar": [202610, 202611]}
        self.assertEqual(FN.cumle(x), "Kasım ayında yolcu sayısı bir yıl öncesine göre %3,1 azaldı (7,20 mn). Dördüncü çeyrek şimdiye dek geçen yıla göre −%1,8; üçüncü çeyrek +%4,6 idi: hız kesiliyor.")
        self.assertIn("hız aynı", FN.cumle(dict(x, q0g=1.1)))
        self.assertIn("hızlanıyor", FN.cumle(dict(x, q0g=-4.8)))
        self.assertIn("aynı kaldı", FN.cumle(dict(x, g=-0.4)))
        p = dict(x, olcu=N.SIRKET["TURSG"][1][0], v=16.4e9, g=20.2, gercek=-7.6, q0g=None, qg=-7.1)
        self.assertEqual(FN.cumle(p), "Kasım ayında prim üretimi bir yıl öncesine göre %20,2 arttı (16,4 mr TL). Enflasyon düşülünce bu %7,6 azalış demek. Dördüncü çeyrek şimdiye dek enflasyon düşülünce geçen yıla göre −%7,1.")
        self.assertIn("şimdiye dek enflasyon düşülünce geçen yıla göre −%7,1; üçüncü çeyrek −%2,0 idi: hız kesiliyor.", FN.cumle(dict(p, q0g=-2.0)))
        self.assertTrue(FN.cumle(dict(p, g=None, tg=40.0, tgercek=6.7, t=30.3e9, qg=None)).startswith("Yılbaşından Kasım ayının sonuna kadar prim üretimi bir yıl öncesine göre %40,0 arttı (30,3 mr TL). Enflasyon düşülünce bu %6,7 artış demek."))
        self.assertIn("arşivde yok", FN.cumle(dict(x, g=None, tg=None)))
        self.assertEqual(FN.cumle(dict(x, olcu=N.SIRKET["THYAO"][1][3], v=85.9, g=1.3)), "Kasım ayında doluluk oranı %85,9; geçen yılın aynı ayından 1,3 puan yüksek.")

    def test_genel_cumle(self):
        """Küçük değişim ne artış ne azalış sayılır; TL ile bildirilen enflasyondan arındırılmış hâliyle sayılır."""
        y, t = N.SIRKET["THYAO"][1][0], N.SIRKET["TURSG"][1][0]
        H = [{"code": "A1", "olcu": y, "ay": 202611, "g": 6.3, "gercek": None}, {"code": "B1", "olcu": y, "ay": 202611, "g": -3.1, "gercek": None}, {"code": "C1", "olcu": t, "ay": 202611, "g": 20.2, "gercek": -7.6}, {"code": "D1", "olcu": t, "ay": 202611, "g": 30.5, "gercek": 0.3}]
        self.assertEqual(FN._genel_cumle(H, []), "Kasım 2026: aylık sayısı geçen yılla karşılaştırılabilen 4 şirketten 1 tanesi büyüyor, 2 tanesi küçülüyor. En çok büyüyen A1 (yolcu sayısı +%6,3), en çok küçülen C1 (prim üretimi −%7,6). TL ile ölçülenlerin hepsi enflasyondan arındırılmıştır.")
        self.assertEqual(FN._genel_cumle(H[:3], []), "")
        self.assertIn("4 şirketten 1 tanesi", FN._genel_cumle(H + [dict(H[0], code="E1", ay=202612)], []))          # yeni ayı tek şirket bildirmişken eski ay anlatılır


class KartHarcama(unittest.TestCase):
    def seri(self, n, f):
        g = [tr.ymd(tr.to_date(20261218) - J.dt.timedelta(days=7 * i)) for i in range(n)][::-1]
        return g, [f(i) for i in range(n)]

    def test_buyume(self):
        """Harcama yılda %50, fiyatlar %25 arttıysa gerçek büyüme %20'dir."""
        s = self.seri(110, lambda i: 100.0 * 1.5 ** (i / 52))
        with mock.patch.object(K.series, "maybe", return_value=s), mock.patch.object(N, "enflasyon", return_value=25.0):
            b = K.buyume("X")
            self.assertEqual((b[-1][0], round(b[-1][1], 6), len(b)), (20261218, 20.0, 55))
            q = K.ceyrekler("X")
            kay = K.ceyrekler("X", 1)
        self.assertEqual({round(x, 6) for x in q.values()}, {20.0})
        self.assertIn(202612, q)
        self.assertEqual((max(kay), min(q), min(kay)), (202612, 202603, 202512))          # hesap yılı ocakta biten şirketin “dördüncü çeyreği” kasım – ocaktır

    def test_atlanan_hafta(self):
        """Yıl içinde bir hafta yoksa 52 kayıt öncesi aynı hafta değildir; o noktalar hesaplanmaz."""
        g, v = self.seri(110, lambda i: 100.0)
        del g[80], v[80]
        with mock.patch.object(K.series, "maybe", return_value=(g, v)), mock.patch.object(N, "enflasyon", return_value=0.0):
            self.assertEqual(max(x for x, _ in K.buyume("X")), g[79])

    def test_iliski(self):
        self.assertAlmostEqual(K.korelasyon([1, 2, 3], [2, 4, 6]), 1.0)
        self.assertAlmostEqual(K.sira_korelasyonu([1, 2, 3, 4], [1, 2, 3, 1000]), 1.0)
        self.assertEqual([K.guc(x) for x in (None, 0.7, 0.4, 0.1, -0.9)], ["", "guclu", "orta", "zayif", "zayif"])

    def test_cumle(self):
        r = {"s": K.SIRKET["THYAO"], "guc": "guclu", "r": 0.82, "r3": 0.12, "koptu": True, "n": 35}
        self.assertEqual(FN.kart_cumle("THYAO", r, -29.3), "Türkiye'de havayolu harcaması son dört haftada enflasyondan arındırılmış %29,3 azaldı. Geçmişte THYAO satışıyla birlikte hareket ediyordu (ilişki 0,82), son üç yılda bu bağ görünmüyor (0,12): bugünkü değişimi satışa taşıma.")
        self.assertIn("birlikte hareket etti (ilişki 0,82", FN.kart_cumle("THYAO", dict(r, koptu=False), 5.0))
        self.assertIn("gösterge sayılmaz", FN.kart_cumle("THYAO", dict(r, koptu=False, guc="zayif"), 0.2))
        self.assertIn("yalnız 8 çeyrek", FN.kart_cumle("THYAO", dict(r, koptu=False, guc="", n=8), 0.2))


if __name__ == "__main__":
    unittest.main()


class Banka(unittest.TestCase):
    """Seriler: kredi yılda %50, tüketici kredisi %25 büyüyor, enflasyon %25; takipteki oran 2,5'ten 3,5'e çıkıyor."""
    def setUp(self):
        g = [tr.ymd(tr.to_date(20261218) - J.dt.timedelta(days=7 * i)) for i in range(80)][::-1]
        ust = lambda a, y: (g, [a * y ** (i / 52) for i in range(80)])
        ara = lambda a, b: (g, [a] * 60 + [b] * 20)
        self.v = {"KREDI": ust(100.0, 1.5), "KREDI.T": ust(20.0, 1.25), "MEVTL": ust(80.0, 1.2), "TAKIP.O": ara(2.5, 3.5), "TAKIP.OT": ara(4.0, 5.7), "TAKIP.OI": ara(2.0, 2.8)}

    def ozet(self):
        with mock.patch.object(B.series, "maybe", side_effect=lambda k, *a: self.v.get(k, ([], []))), mock.patch.object(N, "enflasyon", return_value=25.0):
            return B.ozet()

    def test_ozet(self):
        x = self.ozet()
        self.assertEqual((x["d"], round(x["tl"], 6), round(x["reel"], 6), round(x["tuketici"], 6), round(x["mevduat"], 6)), (20261218, 50.0, 20.0, 0.0, -4.0))
        self.assertEqual((x["oran"], x["oran0"], x["ic"]), (3.5, 2.5, [("Tüketici kredisi ve kart", 5.7, 4.0), ("Ticari krediler", 2.8, 2.0)]))

    def test_cumle(self):
        x = self.ozet()
        self.assertEqual(FB.cumle(x), "Banka kredileri bir yılda %50,0 arttı; enflasyon düşülünce %20,0 büyüdü. Takibe düşen kredilerin oranı %3,5; bir yıl önce %2,5 idi: geciken borcun payı büyüyor. En yüksek olduğu yer: Tüketici kredisi ve kart (%5,7).")
        self.assertIn("yerinde sayıyor", FB.cumle(dict(x, reel=0.4)))
        self.assertIn("enflasyon düşülünce %7,0 küçüldü", FB.cumle(dict(x, reel=-7.0)))
        self.assertIn("azaldı; enflasyon düşülünce", FB.cumle(dict(x, tl=-2.0, reel=-22.0)))
        self.assertIn("belirgin değişim yok", FB.cumle(dict(x, oran0=3.4)))
        self.assertIn("payı küçülüyor", FB.cumle(dict(x, oran0=3.7)))

    def test_eksik(self):
        """Bir yıl öncesi yoksa ya da arada hafta eksikse karşılaştırma yapılmaz; ekran parçası boş kalır."""
        d, v = self.v["KREDI"]
        self.v["KREDI"] = (d[-40:], v[-40:])
        self.assertIsNone(self.ozet())
        self.v["KREDI"] = (d[:50] + d[51:], v[:50] + v[51:])
        self.assertIsNone(self.ozet())
