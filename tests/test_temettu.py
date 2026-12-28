"""Temettünün karşılığı: hüküm, kesinti sayımı ve ekrandaki cümle."""
from __future__ import annotations

import unittest

from bt.model import temettu as T


def _ilk(kar, nakit, **kw):
    return T.hukum(T.Odeme("2025", 100.0, kar, nakit, **kw), 5, (0, 10), None, "$")


class Karsilik(unittest.TestCase):
    def test_sinirlar(self):
        self.assertEqual([T.pay(75, 100), T.pay(76, 100), T.pay(100, 100), T.pay(101, 100), T.pay(1, 0), T.pay(1, -5)], [0, 1, 1, 2, 2, 2])
        self.assertIsNone(T.pay(None, 100))
        self.assertIsNone(T.pay(5, None))
        self.assertIsNone(T.pay(0, 100))

    def test_hukum_iki_olcuye_bakar(self):
        for kar, nakit, bas in ((400, 400, "Karşılığı var: temettüyü hem"), (50, 50, "Karşılığı yok"), (400, 50, "Kâr yetiyor, nakit yetmiyor"), (50, 400, "Nakit yetiyor, kâr yetmiyor"),
                                (110, 110, "Karşılığı var ama pay dar"), (400, 110, "Karşılığı var ama nakitte"), (110, 400, "Karşılığı var ama kârda"), (400, None, "Karşılığı var: temettüyü kâr"), (None, 50, "Karşılığı yok: ödenen, yılın")):
            self.assertTrue(_ilk(kar, nakit)[0].startswith(bas), (kar, nakit, _ilk(kar, nakit)[0]))

    def test_zarar_ve_gyo(self):
        z = _ilk(-10, 400)
        self.assertIn("zararla kapandı", z[1])
        g = _ilk(20, 300, gyo=True)                                  # kâr amortisman yüzünden küçük: hükme girmez
        self.assertTrue(g[0].startswith("Karşılığı var"))
        self.assertIn("işletme nakdine bakıldı", " ".join(g))

    def test_kesinti(self):
        y = {2015 + i: v for i, v in enumerate((1.0, 1.1, 1.2, 0.6, 0.7, 0.7, 0.68, 0.0, 0.5, 0.6))}          # 2018 düştü, 2021'deki %3'lük oynama sayılmaz, 2022 ödenmedi
        self.assertEqual(T.kesinti(y, 2024, 9), (2, 8))                                                       # 2023'ün önceki yılı sıfırdır, kıyaslanmaz
        self.assertEqual(T.kesinti({2023: 1.0, 2024: 0.75}, 2024, 3, {2023: 4, 2024: 3}), (0, 1))              # yıl sınırını aşan ödeme kesinti değildir
        self.assertEqual(T.kesinti({2023: 1.0, 2024: 0.75}, 2024, 3, {2023: 4, 2024: 4}), (1, 1))

    def test_bilinmeyende_susar(self):
        self.assertEqual(T.hukum(None, 0, (0, 0), 99), [])
        self.assertEqual(T.hukum(T.Odeme("2025", None, 5, 5), 1, (0, 2), None), [])


if __name__ == "__main__":
    unittest.main()
