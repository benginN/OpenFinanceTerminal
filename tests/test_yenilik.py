"""YENI ekranı: satırlardaki komutlar gerçekten var olan ekranları açar."""
from tests import sahte  # noqa: F401
import unittest

from bt import fn
from bt.fn import yenilik


class Yenilik(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fn.load_all()

    def test_komutlar_acilir(self):
        for _, bol in yenilik.LISTE:
            for _, xs in bol:
                for soru, cmd, _ in xs:
                    k = cmd.replace("_", "THYAO")
                    self.assertTrue(yenilik.var(k), f"{soru}: {k} diye bir ekran yok")

    def test_bir_kez_yeni(self):
        yenilik.settings.put("yenilik", 0)
        self.assertTrue(yenilik.yeni())
        fn.run("YENI", {})
        self.assertFalse(yenilik.yeni())


if __name__ == "__main__":
    unittest.main()
