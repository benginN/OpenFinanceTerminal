"""Sembolsüz DVD, ERN, SKOR ve SEKT başka bir borsada: listelerin arkasındaki hesap ve ekranlar. Ağa çıkılmaz; beklenen sayılar elle bulunabilir."""
from __future__ import annotations

import unittest

from bt import fn
from bt.core import cache, settings
from bt.core.db import mdb
from bt.fn import _listeler as L, sektor
from bt.model import inst, market, wfin, yurtdisi
from tests.sahte import Dunya, an, gunler, hisse, kot, seri


class Tazelik(unittest.TestCase):
    """wfin.stale: eldeki mali tablo yeniden alınmalı mı"""

    def test_kural(self):
        simdi, gun = an("2027-02-10 12:00"), 86400
        x = {"per": 20260930.0, "q_net": 5.0}
        for ne, z, er, at, beklenen in (("hiç alınmamış", {}, None, None, True), ("üç aydan eski", x, 20270428, simdi - 86 * gun, True), ("aralık çeyreği açıklanmış, tabloda yok", x, 20270428, simdi - 8 * gun, True),
                                        ("aynısı ama bu hafta sorulmuş", x, 20270428, simdi - 6 * gun, False), ("sırada aralık çeyreği var", x, 20270225, simdi - 8 * gun, False),
                                        ("günü bilinmiyor, çeyrek biteli 133 gün", x, None, simdi - 8 * gun, False), ("günü bilinmiyor, 143 gün", x, None, simdi + 2 * gun, True),
                                        ("çeyreklik tablosu olmayan üç ayda bir", {"per": 20260930.0}, 20270428, simdi - 8 * gun, False), ("kaynak bir yıl geride: ısrar edilmez", dict(x, per=20260331.0), 20270428, simdi - 8 * gun, False)):
            now = simdi if at is None or at < simdi else simdi + 10 * gun
            self.assertIs(wfin.stale(z, er, at, now), beklenen, ne)


class Tahta(Dunya):
    """wfin.board: bir borsanın bütün puanları tek seferde; her biri hissenin kendi SKOR ekranındaki sayı olmalı"""

    def banka(self, m, code, ad, fk, roe, val=10.0, cap=5e9, dy=2.0, nm=20.0, **kw):
        r = hisse(m, code, ad, sz=5, ind="Banka", sektor="Finans", **kw)
        kot(r, 10.0, 10.0, vol=val, pe=fk, roe=roe, dy=dy, margin=nm, mcap=cap, ev=cap, avg_vol=val)
        return r

    def setUp(self):
        super().setUp()
        for s, p in (("FX:EURUSD", 1.25), ("FX:USDHKD", 8.0), ("FX:USDCNY", 7.0), ("CMD:USDCNY", 7.0)):
            if inst.get(s):
                kot(inst.get(s), p, p)
        for i in range(12):
            self.banka("DE", f"B{i}.DE", f"Banka{i} AG", 5.0 + i, 4.0 + 2 * (i * 5 % 12), dy=1.0 + i * 7 % 12)

    def test_kendi_ekraniyla_ayni(self):
        T = wfin.board("DE")
        self.assertEqual(len(T), 12)
        for s in T:
            P, _ = wfin.scores(wfin.kin(inst.need(s))[2], s)
            for k in ("score", *market.SCORE):
                self.yakin(T[s].get(k), P[s].get(k), (s, k))
        # en düşük F/K'lı bankanın değer puanı: F/K'da 12 bankanın en iyisi (95,8), verimde 1 ile en kötüsü (4,2) → 50
        self.yakin(T["INT:B0.DE"]["s_deger"], (100 * 11.5 / 12 + 100 * 0.5 / 12) / 2)

    def test_iki_borsadaki_sirket(self):
        """Aynı bankanın iki kâğıdı: dünya evreninde çok işlem göreni durur. Öteki kendi borsasının listesinde yine puanlanır, kendi kopyasıyla kıyaslanmadan."""
        a = self.banka("CN", "601939.SS", "China Construction Bank Corp.", 6.5, 12.0, val=900.0, cap=210e9)
        h = self.banka("HK", "0939.HK", "China Construction Bank Corp.", 4.5, 12.0, val=10.0, cap=240e9)
        self.assertNotIn(h["sym"], yurtdisi.world()[1])
        self.assertIn(a["sym"], yurtdisi.world()[1])
        havuz = wfin.kin(h)[2]
        self.assertEqual((h["sym"] in havuz, a["sym"] in havuz, len(havuz)), (True, False, 13))
        P, _ = wfin.scores(havuz, h["sym"])
        T = wfin.board("HK")
        self.assertEqual(list(T), [h["sym"]])
        self.yakin(T[h["sym"]]["s_deger"], P[h["sym"]]["s_deger"])
        self.assertGreater(T[h["sym"]]["s_deger"], wfin.board("CN")[a["sym"]]["s_deger"])             # aynı şirket Hong Kong'da daha ucuz

    def buyume(self):
        for i in range(12):
            r = inst.need(f"INT:B{i}.DE")
            mdb.ex("INSERT INTO wfin(inst,at,err,ratios) VALUES(?,1,'',?)", r["id"], '{"r_px": 10, "roa": %d, "g_rev": %d, "g_net": %d, "gq_rev": 1, "gq_net": 1}' % (i, i, i))
            mdb.ex("INSERT INTO wsnap(inst,m,d,data) VALUES(?,'DE',20261224,?)", r["id"], '{"c": 10, "m3": %d, "m6": %d, "y1": %d}' % (i, i, i))
        yurtdisi.touch("DE")

    def test_sira(self):
        """Büyüme de bilinince toplam puan çıkar; sıra ve kaç şirket içinde olduğu da gelir."""
        self.buyume()
        T = wfin.board("DE")
        self.assertEqual({x["n"] for x in T.values()}, {12})
        self.assertEqual(sorted(x["i"] for x in T.values()), sorted(1 + sum(y["score"] > x["score"] for y in T.values()) for x in T.values()))
        self.assertTrue(all(len([k for k in market.SCORE if k in x]) == 4 and "s_saglam" not in x for x in T.values()))               # bankada sağlamlık başlığı yok


def deger(x):
    return x["v"] if isinstance(x, dict) else x


class Ekran(Dunya):
    @classmethod
    def setUpClass(cls):
        fn.load_all()

    def ac(self, kod, a="", **p):
        x = fn.run(kod, dict({"a": a} if a else {}, **p))
        self.assertIsNone(x.get("error"), (kod, a, x.get("error")))
        self.b, self.x = [], x

        def topla(bs):
            for b in bs or []:
                if b and b["t"] in ("row", "stack"):
                    topla(b["blocks"])
                elif b:
                    self.b.append(b)
        topla(x["blocks"])
        return x

    def hazir(self, m):
        """Borsanın gece hesabı yapılmış sayılır; yoksa ekran fiyatları ilk kez indirmeye kalkar."""
        mdb.ex("INSERT OR IGNORE INTO wsnap(inst,m,d,data) SELECT id,?,20261224,'{\"c\": 10}' FROM inst WHERE kind=? AND grp=?", m, *yurtdisi._grp(m))
        yurtdisi.touch(m)

    def kutu(self, ad):
        return next((i for b in self.b if b["t"] == "tiles" for i in b["items"] if i["k"] == ad), {})

    def tablo(self, ad):
        t = next((b for b in self.b if b["t"] == "table" and b["title"].startswith(ad)), None)
        self.assertIsNotNone(t, (ad, [b.get("title") for b in self.b]))
        return {deger(r.get("code") or r.get("s") or r.get("sector") or r.get("n")): {k: deger(v) for k, v in r.items()} for r in t["rows"]}

    def yazi(self):
        return " ".join("".join(q if isinstance(q, str) else q["l"] for q in b["text"]) if isinstance(b["text"], list) else b["text"] for b in self.b if b["t"] == "note")

    def denetim(self, k):
        return next(x for x in self.x["controls"] if x["id"] == k)


class Temettu(Ekran):
    def sirket(self, kod, dy, pe=None, nm=10.0, ind="Makine", y1=None, sektor="Sanayi", m="DE", **kw):
        r = hisse(m, kod, kod[:-3] + " AG", ind=ind, sektor=sektor)
        kot(r, 10.0, 10.0, mcap=1e9, dy=dy, pe=pe, margin=nm, **kw)
        if y1 is not None:
            mdb.ex("INSERT INTO wsnap(inst,m,d,data) VALUES(?,?,20261224,?)", r["id"], m, '{"c": 10, "y1": %s}' % y1)
        return r

    def kur(self):
        self.sirket("A.DE", 4.0, 10.0, ex_d=20261230, ex_a=0.4)                 # kârının %40'ını dağıtıyor
        self.sirket("B.DE", 8.0, 20.0, ex_d=20261210, ex_a=0.2)                 # %160
        self.sirket("C.DE", 35.0, 2.0)                                          # %70 ama verim olağan dışı
        self.sirket("D.DE", 6.0, -8.0, nm=-5.0)                                 # zararda
        self.sirket("E.DE", 7.0, 25.0, ind="Konut GYO", sektor="Gayrimenkul")   # %175, GYO'da ölçü değil
        self.sirket("F.DE", 9.0, 5.0, y1=-55)                                   # %45, fiyatı yarıdan çok düşmüş
        self.sirket("G.DE", None, 12.0)                                         # ödemiyor
        self.hazir("DE")

    def test_liste(self):
        self.kur()
        self.ac("DVD", "ALMANYA")
        self.assertEqual((self.denetim("m")["value"], self.x["sub"]), ("DE", "Almanya"))
        T = self.tablo("Verim sıralaması")
        self.assertEqual({k: r["d"] for k, r in T.items()}, {"A.DE": None, "B.DE": "kârını aşıyor", "C.DE": "olağan dışı", "D.DE": "zararda", "E.DE": None, "F.DE": "fiyatı çöktü"})
        for k, pr in (("A.DE", 40), ("B.DE", 160), ("C.DE", 70), ("D.DE", None), ("E.DE", 175), ("F.DE", 45)):
            self.yakin(T[k]["pr"], pr, k)
        self.assertEqual((self.kutu("Temettü veren")["v"], self.kutu("Temettü veren")["s"]), (6, "7 şirketin %86'sı"))
        self.yakin(self.kutu("Medyan verim")["v"], 7.5)                          # 4 6 7 8 9 35
        self.yakin(self.kutu("Toplu verim")["v"], (4 + 8 + 35 + 6 + 7 + 9) / 7)  # ödemeyen de paydada
        self.yakin(self.kutu("Yıllık temettü, €")["v"], (4 + 8 + 6 + 7 + 9) / 100 * 1e9)             # olağan dışı verim tutara girmez
        self.assertEqual((self.kutu("%5'in üstünde")["v"], self.kutu("Kârını aşan")["v"]), (5, 1))
        self.assertEqual((list(self.tablo("Yaklaşan hak")), list(self.tablo("Son hak"))), (["A.DE"], ["B.DE"]))
        self.yakin(self.tablo("Yaklaşan hak")["A.DE"]["exy"], 4.0)

    def test_karindan_odeyen(self):
        self.kur()
        self.ac("DVD", "ALMANYA", k="kar")
        self.assertEqual(set(self.tablo("Verim sıralaması")), {"A.DE", "F.DE"})

    def test_fon_ve_ikinci_pay(self):
        """Şirket listesinde her şirket bir kezdir; kapalı uçlu fonlar istenince gelir ve kâra oranları ölçü sayılmaz."""
        for ad, e in (("Nuveen Municipal Credit Income Fund", True), ("Ares Capital Corporation - Closed End Fund", True), ("Gabelli Dividend & Income Trust", True), ("Northern Trust Corporation", False), ("Shaanxi International Trust Co.", False), ("More Provident Funds Ltd", False)):
            self.assertIs(L.fon({"name": ad, "ind": "Sermaye piyasası"}), e, ad)
        self.assertFalse(L.fon({"name": "Mori Trust Reit", "ind": "Ofis GYO"}))
        for a, b, e in ((1997, 2005, "%99'u"), (5, 5, "%100'ü"), (1, 2005, "%1'den azı"), (0, 9, "%0'ı"), (3, 0, "")):                # tamamı değilse %100, sıfır değilse %0 yazılmaz
            self.assertEqual(L._oran(a, b), e)
        self.kur()
        f = hisse("DE", "FON.DE", "Alman Gelir Income Fund", ind="Sermaye piyasası", sektor="Finans")
        kot(f, 10.0, 10.0, mcap=1e9, dy=12.0, pe=25.0)
        kot(hisse("DE", "A3.DE", "A AG imtiyazlı pay", ind="Makine", sektor="Sanayi"), 10.0, 10.0, dy=11.0)
        for kod, ad, hacim in (("VOW.DE", "Volks AG (A)", 1e4), ("VOW3.DE", "Volks AG (B)", 9e4)):              # aynı şirket, çok işlem göreni kalır
            kot(hisse("DE", kod, ad, ind="Makine", sektor="Sanayi"), 10.0, 10.0, mcap=5e9, dy=5.0, pe=10.0, avg_vol=hacim)
        self.hazir("DE")
        self.ac("DVD", "ALMANYA")
        sirketler = {f"{x}.DE" for x in "ABCDEF"} | {"VOW3.DE"}
        self.assertEqual((set(self.tablo("Verim sıralaması")), self.kutu("Temettü veren")["s"]), (sirketler, "8 şirketin %88'i"))
        self.ac("DVD", "ALMANYA", k="fon")
        T = self.tablo("Verim sıralaması")
        self.assertEqual((set(T) - sirketler, T["FON.DE"]["d"], self.kutu("Kârını aşan")["v"]), ({"FON.DE"}, None, 1))

    def kur_yaz(self, **kw):
        inst.upsert([{"kind": "FX", "code": k, "name": k, "ccy": "TRY"} for k in kw if not inst.get("FX:" + k) and not inst.get("CMD:" + k)])
        for k, v in kw.items():
            kot(inst.get("CMD:" + k) or inst.get("FX:" + k), v, v)

    def test_odemenin_parasi(self):
        """Toronto'da ve New York'ta işlem gören şirketin tutarını kaynak iki yerde de aynı yazar: hangi parayla olduğu yıllık temettüden anlaşılır."""
        self.kur_yaz(USDCAD=1.25)
        for m, kod, ad, px, dy, a in (("CA", "RY.TO", "Royal Bank", 100.0, 4.0, 1.0), ("CA", "ABX.TO", "Barrick", 100.0, 4.0, 0.8), ("CA", "LUG.TO", "Lundin", 100.0, 4.0, 1.7), ("US", "RY", "Royal Bank", 80.0, 4.0, 1.0), ("US", "B", "Barrick", 80.0, 4.0, 0.8), ("US", "DEO", "Diageo", 100.0, 2.0, 1.2), ("US", "KO", "Coca-Cola", 80.0, 4.0, 1.0)):
            kot(hisse(m, kod, ad, ind="Makine", sektor="Sanayi", **({} if m == "CA" or kod == "KO" else {"dup": 1, "ctry": "United Kingdom" if kod == "DEO" else "Canada"})), px, px, mcap=1e9, dy=dy, pe=10.0, ex_d=20261210, ex_a=a)
        self.hazir("CA")
        self.hazir("US")
        for a, bekle in (("KANADA", {"RY.TO": 1.0, "ABX.TO": 1.0, "LUG.TO": 1.7}), ("ABD", {"RY": 0.8, "B": 0.8, "DEO": 1.2, "KO": 1.0})):          # öteki ülkelerin ve yalnız ABD'de işlem görenin tutarına dokunulmaz
            self.ac("DVD", a)
            T = self.tablo("Son hak")
            self.assertEqual(set(T), set(bekle))
            for k, x in bekle.items():
                self.yakin(T[k]["exa"], x, k)
        self.yakin(T["RY"]["exy"], 1.0)

    def test_verimi_bilinmeyen_borsa(self):
        """Kore'nin kaynağı verimi yazmaz: bilinmeyen şirket "ödemiyor" sayılmaz, dünya toplamına da girmez."""
        self.kur()
        self.kur_yaz(EURUSD=1.25, USDKRW=1000.0)
        for i in range(9):
            self.sirket(f"00593{i}.KS", 3.0 if not i else None, 10.0, m="KR")
        self.hazir("KR")
        self.ac("DVD", "GÜNEY KORE")
        self.assertEqual([(i["k"], i["v"], i.get("s")) for b in self.b if b["t"] == "tiles" for i in b["items"]], [("Verimi bilinen", 1, "9 şirketten")])
        self.assertIn("1 şirkette biliniyor", self.yazi())
        self.assertEqual([c["id"] for c in next(b for b in self.b if b["t"] == "table")["cols"] if c["id"] in ("ex", "exa", "d")], [])          # hiçbirinde bilinmeyen sütun açılmaz
        self.ac("DVD", "dünya")
        self.assertEqual((self.kutu("Temettü veren")["v"], self.kutu("Temettü veren")["s"]), (7, "8 şirketin %88'i"))
        self.assertEqual(self.tablo("Yaklaşan hak")["A.DE"]["exs"], "0,4000 €")          # dünya listesinde her satırın parası yazar

    def test_kaynak_verim_yazmiyor(self):
        """Fiyatı Yahoo'dan gelen borsada verim yoktur: boş tablo yerine nedeni yazar."""
        self.sirket("005930.KS", None, m="KR")
        self.hazir("KR")
        self.ac("DVD", "GÜNEY KORE")
        self.assertIn("temettü verimi bilinen hisse yok", self.yazi())
        self.assertIn("Yahoo", self.yazi())

    def test_artan_soz(self):
        self.kur()
        self.ac("DVD", "ALMANYA falanca")
        self.assertTrue(any("falanca" in w for w in self.x["warn"]), self.x["warn"])
        for kod in ("DVD", "ERN", "SKOR"):                                      # "DVD ABD" yazıldı, sonra denetimden Almanya seçildi: istemci yazılanı da yollar
            self.ac(kod, "ABD", m="DE")
            self.assertEqual((self.denetim("m")["value"], self.x["warn"]), ("DE", []), kod)


class Bilanco(Ekran):
    def sirket(self, kod, per=20260930, m="DE", ex=None, mcap=1e9, sektor="Sanayi", **rat):
        r = hisse(m, kod, kod.partition(".")[0] + " AG", ind="Makine", sektor=sektor)
        kot(r, 10.0, 10.0, mcap=mcap, **(ex or {}))
        if rat:
            mdb.ex("INSERT INTO wfin(inst,at,err,ratios) VALUES(?,1,'',?)", r["id"], wfin._dump({k: v for k, v in dict(rat, per=per, r_px=10.0).items() if v is not None}))
        return r

    def test_ayni_ceyrek(self):
        for d, e in ((20260930, True), (20261031, True), (20260831, True), (20261003, True), (20260731, False), (20261130, False), (20261231, False)):
            self.assertIs(L.ceyrek_no(d) == L.ceyrek_no(20260930), e, d)
        self.assertEqual(L.ceyrek_no(20261231) - L.ceyrek_no(20260930), 1)
        self.assertEqual(L.ceyrek_no(20270131), L.ceyrek_no(20261231))

    def kur(self):
        for i, (rev, net, q, q0) in enumerate(((10, 5, 105, 100), (20, 50, 150, 100), (30, -20, 80, 100), (-6, -150, -50, 100), (0, None, 40, -100), (40, 25, 125, 100))):
            self.sirket(f"Q{i}.DE", 20261031 if i == 1 else 20260930, gq_rev=rev, gq_net=net, q_rev=1000.0, q_net=q, q_net0=q0, mcap=(9 - i) * 1e9)
        self.sirket("ESKI.DE", 20260331, gq_rev=500, gq_net=500, q_rev=1.0, q_net=1.0, q_net0=1.0)               # iki çeyrek geride: medyana girmez
        self.sirket("YIL.DE", 20251231, g_rev=77, g_net=7)                                                       # yalnız yıllık tablo
        self.sirket("YOK.DE")
        self.hazir("DE")

    def test_liste(self):
        self.kur()
        self.ac("ERN", "ALMANYA")
        self.assertEqual((self.kutu("Tablosu elde olan")["v"], self.kutu("Tablosu elde olan")["s"]), (8, "9 şirketin %89'u"))
        self.yakin(self.kutu("Satış, medyan")["v"], 15)                          # -6 0 10 20 30 40
        self.yakin(self.kutu("Net kâr, medyan")["v"], 5)                         # -150 -20 5 25 50; geçen yıl zarar eden girmez
        self.yakin(self.kutu("Kârını artıran")["v"], 60)
        self.assertEqual((self.kutu("Zarardan kâra")["v"], self.kutu("Zarardan kâra")["s"]), (1, "kârdan zarara 1"))
        self.assertIn("Bilanço takvimi yok", self.yazi())
        T = self.tablo("Son açıklanan")
        self.assertEqual(list(T), ["Q0.DE", "Q1.DE", "Q2.DE", "Q3.DE", "Q4.DE", "Q5.DE", "ESKI.DE", "YIL.DE"])   # yeni dönem, içinde büyük şirket üstte
        self.assertEqual((T["Q1.DE"]["d"], T["YIL.DE"]["d"], T["YIL.DE"]["g_rev"], T["YIL.DE"]["rev"]), ("2026/10", "2025/12, yıl", 77, None))
        self.yakin(T["Q3.DE"]["m"], -5)

    def test_sirket_bir_kez(self):
        """Aynı bilançoyu taşıyan ikinci ve imtiyazlı pay medyana iki kez girmez."""
        self.kur()
        for kod, ad, hacim in (("VOW.DE", "Volks AG (A)", 1e4), ("VOW3.DE", "Volks AG (B)", 9e4), ("VOWP.DE", "Volks AG imtiyazlı pay", 1e3)):
            r = hisse("DE", kod, ad, ind="Otomobil", sektor="Sanayi")
            kot(r, 10.0, 10.0, mcap=5e8, avg_vol=hacim)
            mdb.ex("INSERT INTO wfin(inst,at,err,ratios) VALUES(?,1,'',?)", r["id"], wfin._dump({"per": 20260930, "gq_rev": 15, "q_rev": 1.0, "q_net": 1.0, "q_net0": 1.0, "r_px": 10.0}))
        self.hazir("DE")
        self.ac("ERN", "ALMANYA")
        self.assertEqual((self.kutu("Tablosu elde olan")["v"], self.kutu("Satış, medyan")["s"]), (9, "7 şirket, son çeyrek"))
        self.assertEqual({"VOW.DE", "VOW3.DE", "VOWP.DE"} & set(self.tablo("Son açıklanan")), {"VOW3.DE"})

    def test_az_sirketin_medyani_yazilmaz(self):
        self.sirket("Q0.DE", gq_rev=10, q_rev=1.0, q_net=1.0)
        self.hazir("DE")
        self.ac("ERN", "ALMANYA")
        self.assertEqual((self.kutu("Tablosu elde olan")["v"], self.kutu("Satış, medyan")), (1, {}))

    def test_takvim(self):
        """ABD'de günler kotasyonla gelir: bugünden öncesi ve 75 günden sonrası takvime girmez."""
        for i in range(12):
            self.sirket(f"U{i}", m="US", ex={"er_d": 20261228 + i % 3, "er_est": int(i == 0), "er_when": "B"})
        self.sirket("GEC", m="US", ex={"er_d": 20261201})
        self.sirket("UZAK", m="US", ex={"er_d": 20270601})
        self.hazir("US")
        self.ac("ERN", "ABD")
        T = self.tablo("Sıradaki bilançolar")
        self.assertEqual(set(T), {f"U{i}" for i in range(12)})
        self.assertEqual((T["U0"]["left"], T["U0"]["w"], T["U0"]["e"], T["U1"]["e"], T["U1"]["left"]), (3, "açılıştan önce", "tahmini", "kesin", 4))             # İstanbul'da 25 Aralık
        self.assertEqual((self.kutu("Bu hafta açıklayacak")["v"], self.kutu("Tablosu elde olan")["v"]), (12, 0))
        self.assertIn("mali tabloları daha inmedi", self.yazi())


class Karne(Tahta, Ekran):
    """Tahta'nın on iki bankası ekranda"""

    def test_liste(self):
        self.hazir("DE")
        T = wfin.board("DE")
        self.ac("SKOR", "ALMANYA")
        self.assertEqual((self.kutu("Puanlanan şirket")["v"], self.kutu("Toplam puanı olan")["v"]), (12, 0))
        self.assertNotIn("score", [o[0] for o in self.denetim("k")["options"]])                                # hiç toplam puan yokken ona göre sıralanamaz
        self.assertIn("Toplam puan şu an 0 şirkette var", self.yazi())
        self.sirali(T, "s_deger", "Değer sıralaması")

    def sirali(self, T, k, ad):
        R = self.tablo(ad)
        for kod, r in R.items():
            self.yakin(r[k], T["INT:" + kod][k], (kod, k))
        v = [r[k] for r in R.values()]
        self.assertEqual((v, [r["i"] for r in R.values()]), (sorted(v, reverse=True), list(range(1, 13))))
        return R

    def test_toplam_puan(self):
        """Şirketlerin yeterince büyük bölümünde toplam puan varsa liste onunla açılır; başlığa göre de sıralanabilir."""
        self.buyume()
        T = wfin.board("DE")
        self.ac("SKOR", "ALMANYA")
        self.assertEqual((self.denetim("k")["value"], self.kutu("Toplam puanı olan")["v"], self.yazi()), ("score", 12, ""))
        R = self.sirali(T, "score", "Puan sıralaması")
        self.assertEqual({k: r["kol"] for k, r in R.items()}, {k: f"{T['INT:' + k]['i']} / 12" for k in R})
        self.assertNotIn("s_saglam", [o[0] for o in self.denetim("k")["options"]])                               # bankada bu başlık yok
        for k, ad in (("s_buyume", "Büyüme sıralaması"), ("s_momentum", "Momentum sıralaması")):
            self.ac("SKOR", "ALMANYA", k=k)
            self.sirali(T, k, ad)

    def test_puansiz_borsa(self):
        kot(hisse("KR", "005930.KS", "Samsung"), 10.0, 10.0)
        self.hazir("KR")
        self.ac("SKOR", "GÜNEY KORE")
        self.assertIn("puanı hesaplanmış şirket yok", self.yazi())


class Sektor(Ekran):
    def sirket(self, kod, sektor, ind, mcap, y1=None, fk=10.0, roe=10.0, pct=0.0, m="DE", **kw):
        r = hisse(m, kod, kod[:-3] + " AG", ind=ind, sektor=sektor)
        kot(r, 10.0, 10.0 / (1 + pct / 100), mcap=mcap, pe=fk, roe=roe, margin=5.0, **kw)
        if y1 is not None:
            mdb.ex("INSERT INTO wsnap(inst,m,d,data) VALUES(?,?,20261224,?)", r["id"], m, '{"c": 10, "y1": %s}' % y1)
        return r

    def kur(self):
        self.sirket("A.DE", "Sanayi", "Makine", 6e9, 50, 12.0, 20.0, 10.0)      # yıl başında 4 milyar
        self.sirket("B.DE", "Sanayi", "Makine", 2e9, 0, 8.0, 10.0)
        self.sirket("C.DE", "Sanayi", "Hava yolu", 1e9, -50, 5.0, 30.0)         # 2 milyar
        self.sirket("D.DE", "Finans", "Banka", 11e9, 10, 10.0, 12.0)            # 10 milyar
        self.hazir("DE")

    def test_sayfa(self):
        self.kur()
        self.ac("SEKT", "ALMANYA sanayi")
        self.assertEqual((self.denetim("m")["value"], self.denetim("sec")["value"], self.x["sub"]), ("DE", "Sanayi", "Sanayi, Almanya"))
        self.yakin(self.kutu("1 yıl")["v"], 12.5)                                # 9 milyar, bir yıl önce 8
        self.yakin(self.kutu("1 yıl")["s"], 12.5 - 100 / 9)                      # bütün borsa 20 milyar, 18'den
        self.yakin(self.kutu("Toplam F/K")["v"], 9 / (6 / 12 + 2 / 8 + 1 / 5))
        self.assertEqual((self.kutu("Toplam F/K")["s"], self.kutu("Medyan ROE")["v"], self.kutu("Medyan ROE")["s"]), ("medyan 8,0", 20, "3 şirketin"))
        self.yakin(self.kutu("Piyasa değeri, €")["v"], 9e9)
        self.assertEqual((self.kutu("Piyasa değeri, €")["s"], self.kutu("Hisse")["v"], self.kutu("Hisse")["s"]), ("borsanın %45'i", 3, "1 yükselen"))
        K = self.tablo("Sanayi kolları")
        self.assertEqual((set(K), K["Makine"]["n"]), ({"Makine", "Hava yolu"}, 2))
        self.yakin(K["Makine"]["w"], 800 / 9)
        T = self.tablo("Şirketler")
        self.assertEqual(list(T), ["A.DE", "B.DE", "C.DE"])
        self.yakin(T["C.DE"]["wc"], 100 / 9)

    def test_mkt_ile_ayni(self):
        """Aynı sektörün sayısı MKT'de ne ise burada da odur."""
        self.kur()
        for sec in ("Sanayi", "Finans"):
            self.ac("SEKT", m="DE", sec=sec)
            a = {k: self.kutu(k).get("v") for k in ("1 yıl", "Yılbaşı", "Medyan ROE", "Hisse")}
            self.ac("MKT", m="DE", sec=sec)
            self.assertEqual({k: self.kutu(k).get("v") for k in ("1 yıl", "Medyan ROE", "Hisse")}, {k: a[k] for k in ("1 yıl", "Medyan ROE", "Hisse")})

    def test_degeri_bilinmeyen_borsa(self):
        """Kore'nin kaynağı piyasa değeri yazmaz: değeri bilinen tek şirket sektörün kendisi sayılmaz, getiri ortadaki hissenindir."""
        for i, v in enumerate((40.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)):
            self.sirket(f"00593{i}.KS", "Teknoloji", "Yarı iletken" if i < 6 else "Yazılım", None if i else 1e15, fk=None if i else 5.0, roe=None, pct=v, m="KR")
        for i in range(8):
            self.sirket(f"00010{i}.KS", "Finans", "Banka", None, fk=None, roe=None, pct=-1.0, m="KR")
        self.hazir("KR")
        self.ac("SEKT", "GÜNEY KORE teknoloji")
        K = [(i["k"].rpartition(", ")[2], i["v"], i["s"]) for b in self.b if b["t"] == "tiles" for i in b["items"]]
        self.assertEqual([k[0] for k in K], ["medyan", "KRW", "Hisse"])                             # tek şirketin F/K'sı sektörün medyanı diye yazılmaz
        self.yakin(K[0][1], 4.0)                                                                    # 1 2 3 4 5 6 40
        self.yakin(K[0][2], 5.0)                                                                    # borsanın ortadaki hissesi −%1
        self.assertEqual(K[1:], [("KRW", None, "kaynakta eksik"), ("Hisse", 7, "7 yükselen")])
        self.assertIn("ortadaki (medyan) hissenindir", self.yazi())
        self.assertFalse({"line", "tree"} & {b["t"] for b in self.b})
        kol, ls = self.tablo("Sanayi kolları"), next(b for b in self.b if b["t"] == "table" and b["title"] == "Şirketler")
        self.yakin(kol["Yarı iletken"]["pct"], 3.5)                                                 # 1 2 3 4 5 40
        self.assertEqual((kol["Yazılım"]["n"], kol["Yazılım"]["pct"]), (1, None))
        self.assertFalse({"mcap", "wc"} & {c["id"] for c in ls["cols"]})
        self.ac("SEKT", "GÜNEY KORE")
        self.assertEqual(self.denetim("sec")["value"], "Finans")                                    # değer bilinmiyorsa önce en kalabalık sektör

    def test_medyanda_sirket_bir_kez(self):
        """İki pay grubu olan şirket medyanda bir kez sayılır; kutu, karşılaştırma tablosu ve MKT aynı sayıyı yazar."""
        for i, k in enumerate("ABCD"):
            self.sirket(f"{k}.DE", "Sanayi", "Makine", 1e9, roe=10.0 * (i + 1))
        for kod, ad, hacim in (("VOW.DE", "Volks AG (A)", 1e4), ("VOW3.DE", "Volks AG (B)", 9e4)):
            kot(hisse("DE", kod, ad, ind="Makine", sektor="Sanayi"), 10.0, 10.0, mcap=5e9, pe=10.0, roe=50.0, avg_vol=hacim)
        self.hazir("DE")
        self.ac("SEKT", "ALMANYA sanayi")
        T = {deger(r["n"]): r for r in next(b for b in self.b if b["t"] == "table" and b["title"].startswith("Borsadan farkı"))["rows"]}
        self.assertEqual((self.kutu("Medyan ROE")["v"], self.kutu("Medyan ROE")["s"], T["ROE"]["m"], T["ROE"]["all"], T["ROE"]["c"]), (30, "5 şirketin", 30, 30, "5"))
        self.ac("MKT", m="DE", sec="Sanayi")
        self.assertEqual(self.kutu("Medyan ROE")["v"], 30)

    def test_soz(self):
        self.kur()
        for a, sec in (("ALMANYA", "Finans"), ("ALMANYA finans", "Finans"), ("ALMANYA hava yolu", "Sanayi"), ("ALMANYA banka", "Finans"), ("almanya SANAYİ", "Sanayi")):
            self.ac("SEKT", a)
            self.assertEqual((self.denetim("sec")["value"], self.x["warn"]), (sec, []), a)
        self.ac("SEKT", "ALMANYA falanca")                                      # bilinmeyen söz: en değerlisi açılır ama söylenir
        self.assertEqual(self.denetim("sec")["value"], "Finans")
        self.assertTrue(any("falanca" in w for w in self.x["warn"]), self.x["warn"])

    def test_borsa_degisince(self):
        """Denetimden borsa değişince sektör kaybolmaz; BIST'in adı dünya sınıflamasına, dünyanınki BIST'inkine çevrilir."""
        self.kur()
        for p, sec in (({"a": "ABD sanayi"}, "Sanayi"), ({"a": "Ulaştırma"}, "Sanayi"), ({"sec": "Ulaştırma"}, "Sanayi"), ({"a": "bankacılık"}, "Finans"), ({"sec": "Sanayi", "a": "ABD finans"}, "Sanayi")):
            self.ac("SEKT", m="DE", **p)
            self.assertEqual((self.denetim("sec")["value"], self.x["warn"]), (sec, []), p)
        inst.upsert([{"kind": "EQ", "code": k, "name": k, "sector": s} for k, s in (("BNK", "Bankacılık"), ("ARC", "Aracı kurum"), ("UCK", "Ulaştırma"), ("TEK", "Teknoloji"))])
        self.addCleanup(lambda: mdb.ex("DELETE FROM inst WHERE kind='EQ' AND code IN ('BNK','ARC','UCK','TEK')"))
        for p, sec, uyari in (({"sec": "Finans"}, "Bankacılık", True), ({"sec": "Teknoloji"}, "Teknoloji", False), ({"sec": "Sağlık"}, "Bankacılık", True), ({"a": "ulaştırma"}, "Ulaştırma", False), ({"s": "INT:C.DE"}, "Ulaştırma", True), ({"s": "EQ:TEK"}, "Teknoloji", False)):
            c = fn.Ctx(fn.lookup("SEKT"), dict(p, m="TR"))
            c.r = inst.need(p["s"]) if "s" in p else None
            self.assertEqual((sektor._pick(c), bool(c.warns)), (sec, uyari), p)
        settings.set("pazar", "DE")
        self.addCleanup(settings.set, "pazar", "TR")
        self.ac("SEKT", "sanayi")
        self.assertEqual(self.denetim("m")["value"], "DE")
        self.assertIn("işlem gören şirket yok", fn.run("SEKT", {"a": "ulaştırma"})["error"]["msg"])          # BIST ekranlarındaki bağlantı ülke adı yazmaz, yine BIST açılır

    def test_hisseyle(self):
        """SAP.DE SEKT: hissenin kendi borsası ve sektörü."""
        self.kur()
        self.ac("SEKT", s="INT:C.DE")
        self.assertEqual((self.denetim("m")["value"], self.denetim("sec")["value"]), ("DE", "Sanayi"))
        self.assertEqual([r["_s"] for r in self.tablo("Şirketler").values()], ["", "", "hl"])

    def test_cizgi_kutuyla_ayni(self):
        """Fiyat çizgisinin bir yıllık değişimi kutudaki sayıdır: yeni halka açılan ve payını sulandıran girmez."""
        G = gunler(20261224, 262)
        yol = {"A.DE": (10 / 1.5, 6e9, 50), "B.DE": (10.0, 2e9, 0), "C.DE": (20.0, 1e9, -50), "D.DE": (50000.0, 1e6, -99.98)}
        for k, (ilk, cap, y1) in yol.items():
            r = self.sirket(k, "Sanayi", "Makine", cap, y1)
            seri(r, {g: ilk + (10.0 - ilk) * i / 261 for i, g in enumerate(G)})
        seri(self.sirket("YENI.DE", "Sanayi", "Makine", 50e9), {g: 5.0 + i / 20 for i, g in enumerate(G[-101:])})
        self.hazir("DE")
        cache.write("wavg:DE", {"d": G, "v": [100.0 + i for i in range(262)], "own": 1})
        d, lv, k, own = yurtdisi.basket("DE", [*yol, "YENI.DE"])
        self.assertEqual((d, k[-1], own), (G, 361.0, True))
        self.yakin(lv[-1], 112.5)
        self.yakin(yurtdisi.grow(yurtdisi.snap("DE")[1].values(), "y1"), 12.5)
        self.assertEqual(yurtdisi.basket("DE", ["YENI.DE"]), ([], [], [], True))


if __name__ == "__main__":
    unittest.main()
