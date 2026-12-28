"""Aynı büyüklük geçtiği her ekranda aynı sayı mı?

Uydurma piyasa (tests/ornek.py) iki anda kurulur: BIST kapanmış ve bülteni gelmiş, New York açık; sonra BIST'in seansı sürüyor, kotasyonlar dünkü bültenden ilerlemiş.
Ekranlar gerçekten çalıştırılır, sayılar aşağıda elle yazılı yerlerden okunur. Yazılan yer bulunamazsa ya da boşsa sınama düşer: sütunu kaldıran, adını değiştiren listeyi de düzeltsin.

Yerin yazımı (ekran adları EKRAN sözlüğündedir):
    DES@px        sembolün başlığı
    DES:F/K       kutu ya da ad–değer satırı
    DES:F/K~      o kutunun altındaki yazıda geçen sayı
    MKT.fk        sembolün kendi satırındaki sütun; ekranda kaç tabloda varsa hepsi
    DVD/Ad.dy     yalnız adı yazılı tablodaki satırı
    FA[ROE].ttm   adı yazılı satırın sütunu; [1] ilk satır
    IMAP#c        haritadaki kutusu: c renk, w alan
    GP$           grafiğin (ekrandaki ilk çizgi ya da mum grafiğinin) son noktası
    …>            yazılan yer bir fiyat düzeyidir; başlıktaki fiyatın ona yüzde uzaklığı alınır. …< tersi: düzeyin fiyata uzaklığı
    …?            sembol o listeye her zaman girmez; girdiyse sayısı aynı olmalı
Bir ekran bu büyüklüklerden birini yeni göstermeye başlarsa yerini listeye ekle.

Bilerek ayrı olanlar listede yoktur, hepsi ekranında yazar: COMP son kapanışa kadar hesaplar (başlığında günleri var); RV'nin medyanı "benzerler, kendisi hariç"; yabancı hissede FA'nın sütunları şirketin
tablosundan, kutular ve listeler CNBC'nin oranlarındandır; yabancı endeksin COMP'u TL ile ve XU100'e karşıdır; BETA endekslerde haftalıktır."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KUR = "2026-12-24T19:30"
ANLAR = {"bülten gelmiş": (KUR, False), "seans açık": ("2026-12-25T15:00", True)}

EKRAN = {
    **{k: (k, {"s": "{s}"}) for k in ("DES", "HP", "COMP", "RV", "SKOR", "DVD", "DCF", "TA", "BETA", "HVT", "FA", "GP", "ANR", "EE", "ORT")},
    "FA oran": ("FA", {"s": "{s}", "t": "oran"}), "DCF model": ("DCF", {"s": "{s}", "t": "model"}), "SKOR liste": ("SKOR", {}), "DVD liste": ("DVD", {}), "ANR liste": ("ANR", {}),
    "EQS": ("EQS", {"m": "{m}", "q": 'kod="{k}"', "cols": "{cols}"}), "EQS dünya": ("EQS", {"m": "W", "q": 'kod="{k}"', "cols": "{cols}"}),
    "MKT": ("MKT", {"m": "{m}"}), "MKT sektör": ("MKT", {"m": "{m}", "sec": "{sec}"}), "TOP": ("TOP", {"m": "{m}"}), "MOST": ("MOST", {"m": "{m}", "min": "0"}), "MOST dünya": ("MOST", {"m": "W", "min": "0"}),
    "IMAP": ("IMAP", {"m": "{m}"}), "IMAP yıl": ("IMAP", {"m": "{m}", "k": "y1", "w": "mcap_s"}), "IMAP dünya": ("IMAP", {"m": "W"}),
    "BIST": ("BIST", {"sec": "{sec}"}), "BIST sektörler": ("BIST", {"v": "s"}), "SEKT": ("SEKT", {"sec": "{sec}"}), "IMOV": ("IMOV", {"s": "IDX:XU100"}),
    "MON": ("MON", {"l": "{l}"}), "MON teknik": ("MON", {"l": "{l}", "v": "t"}), "PORT": ("PORT", {"pf": "{pf}"}), "WEI": ("WEI", {}), "BORS": ("BORS", {}),
}

BIST = {
    "fiyat": "DES@px | DES$ | GP$ | HP[1].c | MKT.px | MKT sektör.px | EQS.px | BIST.px | SEKT.px | MOST.px | TOP.px? | MON.px | MON teknik.px | PORT.px | DCF:Fiyat, {pb} | ANR liste.px",
    "gün": "DES@pct | HP[1].ch | MKT.pct | MKT sektör.pct | EQS.pct | BIST.pct | SEKT.pct | MOST.chg | TOP.pct? | MON.pct | MON teknik.pct | PORT.pct | IMOV.chg | IMAP#c | TOP#c | MKT#c | MKT sektör#c",
    "tarih": "DES@d | HP[1].d",
    "piyasa değeri": "DES[Piyasa değeri, TL].me | RV.mcap | SKOR.mcap | SKOR liste.mcap | MKT.mcap | MKT sektör.mcap | EQS.mcap | BIST.mcap_s | SEKT.mcap_s | BETA.mcap | DVD liste.mcap | DCF model:Piyasa değeri | ORT:Piyasa değeri | MKT#w | IMAP yıl#w",
    "F/K": "DES[F/K].me | RV.fk | RV[F/K].me | SKOR.fk | SKOR[F/K].v | SKOR liste.fk | FA oran[F/K].now | ANR[F/K].a | MKT.fk | MKT sektör.fk | EQS.fk | BIST.fk | SEKT.fk | MON.fk | MON teknik.fk",
    "PD/DD": "DES[PD/DD].me | RV.pddd | RV[PD/DD].me | SKOR[PD/DD].v | FA oran[PD/DD].now | ANR[PD/DD].a | MKT.pddd | MKT sektör.pddd | EQS.pddd | BIST.pddd | SEKT.pddd | MON teknik.pddd",
    "ROE": "DES[ROE].me | RV.roe | SKOR[ROE].v | SKOR liste.roe | FA oran[ROE].now | DVD liste.roe | MKT.roe | MKT sektör.roe | EQS.roe | BIST.roe | SEKT.roe",
    "net marj": "FA oran[Net marj].now | MKT.nm | MKT sektör.nm | EQS.nm",
    "temettü verimi": "DES[Temettü verimi].me | DVD:Verim | DVD liste/Verim sıralaması.dy | RV.dy | SKOR[Temettü verimi].v | FA oran[Temettü verimi].now | MKT.dy | MKT sektör.dy | EQS.dy | BIST.dy | MON teknik.dy",
    "beta": "DES[Beta].me | BETA:Beta | BETA.beta | COMP.beta | MKT.beta | MKT sektör.beta | EQS.beta | MON teknik.beta",
    "endeks korelasyonu": "BETA:Korelasyon | BETA.corr | COMP.corr | EQS.corr",
    "oynaklık, 60 gün": "DES:Oynaklık, 60 gün | EQS.vol60",
    "oynaklık, 1 yıl": "DES:Oynaklık, 1 yıl | HVT:Oynaklık, 1 yıl | BETA:Oynaklık, yıllık | BETA.vol | COMP.vol | EQS.vol250",
    "en sert düşüş": "DES:En sert düşüş, 1 yıl | COMP.dd",
    "RSI": "DES:RSI 14 | TA[RSI 14].v | EQS.rsi | MON.rsi | MON teknik.rsi",
    "1 hafta": "DES[TL (temettü dahil)].w1 | MKT.w1 | MKT sektör.w1 | EQS.w1 | BIST.w1 | MON.w1",
    "1 ay": "DES[TL (temettü dahil)].m1 | MKT.m1 | MKT sektör.m1 | EQS.m1 | BIST.m1 | SEKT.m1 | MON.m1",
    "3 ay": "DES[TL (temettü dahil)].m3 | SKOR[3 ay].v | MKT.m3 | MKT sektör.m3 | EQS.m3 | MON.m3",
    "6 ay": "DES[TL (temettü dahil)].m6 | EQS.m6",
    "yılbaşı": "DES[TL (temettü dahil)].ytd | MKT.ytd | MKT sektör.ytd | EQS.ytd | BIST.ytd | SEKT.ytd | MON.ytd",
    "1 yıl": "DES[TL (temettü dahil)].y1 | DVD[1 yıl].t | RV.y1 | SKOR.y1 | SKOR liste.y1 | DVD liste.y1 | BETA.y1 | MKT.y1 | MKT sektör.y1 | EQS.y1 | BIST.y1 | MON.y1 | IMAP yıl#c",
    "52 hafta zirvesine uzaklık": "DES:52 haftanın en yükseği> | EQS.hi52",
    "52 hafta dibine uzaklık": "DES:52 haftanın en düşüğü> | EQS.lo52",
    "52 hafta aralığındaki yeri": "EQS.rng52 | MON.pos | MON teknik.pos",
    "50 günlük ortalamaya uzaklık": "TA[50 günlük ortalama].v> | EQS.sma50 | MON teknik.sma50",
    "200 günlük ortalamaya uzaklık": "TA[200 günlük ortalama].v> | EQS.sma200 | MON teknik.sma200",
    "işlem hacmi": "DES:İşlem hacmi | MKT.val? | MOST.val | TOP.val? | EQS.val",
    "göreli hacim": "DES:Hacim / 20 gün ort. | MOST.rvol | EQS.rvol | MON.rvol | MON teknik.rvol",
    "puan": "SKOR:Toplam puan | SKOR.score | SKOR liste.score | EQS.score | BIST.score | SEKT.score",
    "değer puanı": "SKOR:Değer | SKOR.s_deger | SKOR liste.s_deger | EQS.s_deger",
    "kalite puanı": "SKOR:Kalite | SKOR.s_kalite | SKOR liste.s_kalite | EQS.s_kalite",
    "büyüme puanı": "SKOR:Büyüme | SKOR.s_buyume | SKOR liste.s_buyume | EQS.s_buyume",
    "momentum puanı": "SKOR:Momentum | SKOR.s_momentum | SKOR liste.s_momentum | EQS.s_momentum",
    "sektör": "DES:Sektör | MKT.sector | EQS.sector | SKOR liste.sector | DVD liste.sector | IMOV.sector | MKT#g | IMAP#g",
    "yabancı payı": "DES:Yabancı payı | BIST.yab | SEKT.yab | EQS.yab",
    "hedef fiyat": "DES:Hedef fiyat | ANR:Hedef fiyat | EE:Hedef fiyat | ANR liste.t",
    "hedefe uzaklık": "DES:Hedefe uzaklık | DES:Hedef fiyat< | ANR:Potansiyel | ANR liste.up | EE:Hedef fiyat~ | MON.tp | MON teknik.tp",
    "dolaşımdaki pay": "DES:Halka açıklık | SEKT.ff",
    "benzerlerin F/K medyanı": "DES[F/K].es | RV[F/K].sec",
    "benzerlerin PD/DD medyanı": "DES[PD/DD].es | RV[PD/DD].sec",
    "sektörün F/K medyanı": "SKOR[F/K].med | FA oran[F/K].sec | ANR[F/K].s | BIST sektörler[{sec}].fk | MKT[{sec}].fk | SEKT[F/K].m",
    "sektörün PD/DD medyanı": "SKOR[PD/DD].med | FA oran[PD/DD].sec | ANR[PD/DD].s | BIST sektörler[{sec}].pddd | SEKT[PD/DD].m",
    "sektörün ROE medyanı": "SKOR[ROE].med | FA oran[ROE].sec | BIST sektörler[{sec}].roe | MKT[{sec}].roe | SEKT[ROE].m",
    "sektörün günü": "BIST sektörler[{sec}].pct | MKT[{sec}].pct | MKT sektör:Gün | SEKT:Bugün",
    "sektörün 1 ayı": "MKT[{sec}].m1 | MKT sektör:1 ay | SEKT:1 ay",
    "sektörün 1 yılı": "MKT[{sec}].y1 | MKT sektör:1 yıl | SEKT:1 yıl",
    "sektörün piyasa değeri": "BIST sektörler[{sec}].mcap | MKT[{sec}].mcap | MKT sektör:Piyasa değeri | SEKT:Piyasa değeri",
}
BIST_SANAYI = {
    "FD/FAVÖK": "DES[FD/FAVÖK].me | RV.fd_favok | RV[FD/FAVÖK].me | SKOR[FD/FAVÖK].v | FA oran[FD/FAVÖK].now | ANR[FD/FAVÖK].a | MKT.fd_favok | MKT sektör.fd_favok | EQS.fd_favok | BIST.fd_favok | SEKT.fd_favok",
    "FD/Satış": "RV.fd_satis | RV[FD/Satış].me | SKOR[FD/Satış].v | FA oran[FD/Satış].now | EQS.fd_satis",
    "FAVÖK marjı": "DES[FAVÖK marjı].me | RV.ebitdam | SKOR[FAVÖK marjı].v | FA oran[FAVÖK marjı].now | EQS.ebitdam",
    "net borç/FAVÖK": "DES[Net borç/FAVÖK].me | RV.nde | SKOR[Net borç/FAVÖK].v | FA oran[Net borç/FAVÖK].now | EQS.nde",
    "satış büyümesi": "DES[Satış büyümesi (reel)].me | RV.g_rev | SKOR[Satış büyümesi (reel)].v | EQS.g_rev | BIST.g_rev | SEKT.g_rev",
    "net borç": "FA:Net borç | DCF model:Net borç",
    "benzerlerin FD/FAVÖK medyanı": "DES[FD/FAVÖK].es | RV[FD/FAVÖK].sec",
    "sektörün FD/FAVÖK medyanı": "SKOR[FD/FAVÖK].med | FA oran[FD/FAVÖK].sec | ANR[FD/FAVÖK].s | BIST sektörler[{sec}].fd_favok | SEKT[FD/FAVÖK].m",
}
BIST_BANKA = {
    "net faiz marjı": "DES[Net faiz marjı].me | RV.nim | SKOR[Net faiz marjı].v | FA oran[Net faiz marjı].now",
    "risk maliyeti": "DES[Risk maliyeti].me | RV.cor | FA oran[Risk maliyeti].now",
    "gider/gelir": "DES[Gider/gelir].me | RV.cir | FA oran[Gider/gelir].now",
    "net kâr büyümesi": "DES[Net kâr büyümesi (reel)].me | RV.g_net | EQS.g_net",
    "satış büyümesi": "EQS.g_rev | BIST.g_rev | SEKT.g_rev",
}
# Yabancı hissede getiri yalnız fiyattandır (satırın adında yazar). Tek borsanın ekranında tutarlar o borsanın parasıyla, dünya listelerinde dolardır.
DUNYA = {
    "fiyat": "DES@px | DES$ | GP$ | HP[1].c | MKT.px | MKT sektör.px | EQS.px | EQS dünya.px | MOST.px | MOST dünya.px? | TOP.px | MON.px | MON teknik.px | PORT.px | DCF:Fiyat, {pb}",
    "gün": "DES@pct | HP[1].ch | MKT.pct | MKT sektör.pct | EQS.pct | EQS dünya.pct | MOST.chg | MOST dünya.chg? | TOP.pct | MON.pct | MON teknik.pct | PORT.pct | IMAP#c | IMAP dünya#c | MKT#c | MKT sektör#c",
    "tarih": "DES@d | HP[1].d | DES:Son işlem günü",
    "piyasa değeri": "DES[Piyasa değeri, {pb}].me | MKT.mcap | MKT sektör.mcap | EQS.mcap | MKT#w | IMAP yıl#w",
    "piyasa değeri, $": "RV.mcap | EQS dünya.mcap | IMAP dünya#w",
    "F/K": "DES[F/K].me | RV.fk | RV[F/K].me | FA oran[F/K].now | MKT.fk | MKT sektör.fk | EQS.fk | EQS dünya.fk | TOP.fk | MON teknik.fk",
    "PD/DD": "DES[PD/DD].me | RV.pddd | RV[PD/DD].me | FA oran[PD/DD].now | MKT.pddd | MKT sektör.pddd | EQS.pddd | EQS dünya.pddd | MON teknik.pddd",
    "ROE": "DES[ROE].me | FA oran[ROE].now | MKT.roe | MKT sektör.roe | EQS.roe | EQS dünya.roe",
    "net marj": "DES[Net marj].me | FA oran[Net marj].now | MKT.nm | MKT sektör.nm | EQS.nm | EQS dünya.nm",
    "temettü verimi": "DES[Temettü verimi].me | FA oran[Temettü verimi].now | MKT.dy | MKT sektör.dy | EQS.dy | EQS dünya.dy | MON teknik.dy",
    "beta": "DES[Beta].me | BETA:Beta | COMP.beta | MKT.beta | MKT sektör.beta | EQS.beta | EQS dünya.beta | MON teknik.beta",
    "benzerlerin F/K medyanı": "DES[F/K].es | RV[F/K].sec",
    "benzerlerin PD/DD medyanı": "DES[PD/DD].es | RV[PD/DD].sec",
    "endeks korelasyonu": "BETA:Korelasyon | COMP.corr | EQS.corr | EQS dünya.corr",
    "oynaklık, 60 gün": "DES:Oynaklık, 60 gün | EQS.vol60 | EQS dünya.vol60",
    "oynaklık, 1 yıl": "DES:Oynaklık, 1 yıl | HVT:Oynaklık, 1 yıl | BETA:Oynaklık, yıllık | COMP.vol | EQS.vol250",
    "en sert düşüş": "DES:En sert düşüş, 1 yıl | COMP.dd",
    "RSI": "DES:RSI 14 | TA[RSI 14].v | EQS.rsi | EQS dünya.rsi | MON teknik.rsi",
    "1 hafta": "DES[{para}, yalnız fiyat].w1 | MKT.w1 | MKT sektör.w1 | EQS.w1 | EQS dünya.w1 | MON.w1",
    "1 ay": "DES[{para}, yalnız fiyat].m1 | MKT.m1 | MKT sektör.m1 | EQS.m1 | EQS dünya.m1 | MON.m1",
    "3 ay": "DES[{para}, yalnız fiyat].m3 | MKT.m3 | EQS.m3 | EQS dünya.m3 | MON.m3",
    "6 ay": "DES[{para}, yalnız fiyat].m6 | EQS.m6",
    "yılbaşı": "DES[{para}, yalnız fiyat].ytd | MKT.ytd | MKT sektör.ytd | EQS.ytd | EQS dünya.ytd | MON.ytd",
    "1 yıl": "DES[{para}, yalnız fiyat].y1 | DVD[1 yıl].p | MKT.y1 | MKT sektör.y1 | EQS.y1 | EQS dünya.y1 | MON.y1 | IMAP yıl#c",
    "52 hafta zirvesine uzaklık": "DES:52 haftanın en yükseği> | EQS.hi52",
    "52 hafta dibine uzaklık": "DES:52 haftanın en düşüğü> | EQS.lo52",
    "52 hafta aralığındaki yeri": "EQS.rng52 | EQS dünya.rng52 | MON.pos | MON teknik.pos",
    "50 günlük ortalamaya uzaklık": "TA[50 günlük ortalama].v> | EQS.sma50 | MON teknik.sma50",
    "200 günlük ortalamaya uzaklık": "TA[200 günlük ortalama].v> | EQS.sma200 | MON teknik.sma200",
    "işlem hacmi": "DES:İşlem hacmi | MKT.val | MOST.val | EQS.val",
    "işlem hacmi, $": "EQS dünya.val | MOST dünya.val?",
    "göreli hacim": "DES:Hacim / ortalama | MOST.rvol | EQS.rvol | MON teknik.rvol",
    "sektör": "DES:Sektör | MKT.sector | EQS.sector | EQS dünya.sector | MKT#g | IMAP#g",
    "sanayi kolu": "DES:Sanayi kolu | MKT sektör#g",
    "sektörün günü": "MKT[{sec}].pct | MKT sektör:Gün",
    "sektörün 1 yılı": "MKT[{sec}].y1 | MKT sektör:1 yıl",
    "sektörün piyasa değeri": "MKT[{sec}].mcap | MKT sektör:Piyasa değeri",
    "sektörün F/K medyanı": "MKT[{sec}].fk | MKT sektör:Medyan F/K",
}
DUNYA_TABLO = {
    "ROE, tablodan": "FA[ROE].ttm | DES[ROE].ttm?",
    "net marj, tablodan": "FA[Net marj].ttm | DES[Net marj].ttm",
}
DUNYA_SANAYI = {
    "FD/FAVÖK": "DES[FD/FAVÖK].me | RV.fd_favok | FA oran[FD/FAVÖK].now | MKT.fd_favok | EQS.fd_favok | EQS dünya.fd_favok",
    "benzerlerin FD/FAVÖK medyanı": "DES[FD/FAVÖK].es | RV[FD/FAVÖK].sec",
    "F/S": "DES[F/S].me | MKT.fs | MKT sektör.fs | EQS.fs",
    "borç/özkaynak": "FA oran[Borç/özkaynak].now | EQS.de",
}
DUNYA_BANKA = {
    "ROE, benzerler": "DES[ROE].me | RV.roe | SKOR[ROE].v",
    "net marj, benzerler": "DES[Net marj].me | RV.nm | SKOR[Net marj].v",
    "temettü verimi, benzerler": "DES[Temettü verimi].me | RV.dy | SKOR[Temettü verimi].v",
    "F/K, puan": "DES[F/K].me | SKOR.fk | SKOR[F/K].v",
    "PD/DD, puan": "DES[PD/DD].me | SKOR[PD/DD].v",
    "net faiz marjı": "DES[Net faiz marjı].me | FA[Net faiz marjı].ttm | FA oran[Net faiz marjı].now | RV.nim | SKOR[Net faiz marjı].v",
    "kredi/mevduat": "DES[Kredi/mevduat].me | FA[Kredi/mevduat].ttm | RV.ldr | SKOR[Kredi/mevduat].v",
    "1 yıl, puan": "DES[{para}, yalnız fiyat].y1 | SKOR.y1 | SKOR[1 yıl].v",
    "puan": "SKOR:Toplam puan | SKOR.score",
    "değer puanı": "SKOR:Değer | SKOR.s_deger",
    "kalite puanı": "SKOR:Kalite | SKOR.s_kalite",
    "momentum puanı": "SKOR:Momentum | SKOR.s_momentum",
    "kolun F/K ortası": "SKOR[F/K].med | FA oran[F/K].med",
    "kolun PD/DD ortası": "SKOR[PD/DD].med | FA oran[PD/DD].med",
    "kolun ROE ortası": "SKOR[ROE].med | FA oran[ROE].med",
}
ENDEKS = {
    "fiyat": "DES@px | DES$ | GP$ | HP[1].c | WEI.px | BORS.px | MON.px",
    "gün": "DES@pct | HP[1].ch | WEI.pct | BORS.pct | MON.pct",
    "tarih": "DES@d | HP[1].d",
    "oynaklık, 1 yıl": "DES:Oynaklık, 1 yıl | HVT:Oynaklık, 1 yıl",
    "1 hafta": "DES[{birim}].w1 | WEI.w1 | BORS.w1 | MON.w1",
    "1 ay": "DES[{birim}].m1 | WEI.m1 | BORS.m1 | MON.m1",
    "3 ay": "DES[{birim}].m3 | WEI.m3 | BORS.m3 | MON.m3",
    "yılbaşı": "DES[{birim}].ytd | WEI.ytd | BORS.ytd | MON.ytd",
    "1 yıl": "DES[{birim}].y1 | WEI.y1 | BORS.y1 | MON.y1",
    "52 hafta zirvesine uzaklık": "DES:52 haftanın en yükseği>",
    "52 hafta aralığındaki yeri": "WEI.pos | MON.pos",
}
XU100 = {
    "gün, katkılar ekranı": "DES@pct | IMOV:Endeks değişimi",
    "en sert düşüş": "DES:En sert düşüş, 1 yıl | COMP.dd",
    "oynaklık, kıyas": "DES:Oynaklık, 1 yıl | COMP.vol",
}
KODLAR = {
    "EQ:KCHOL": (BIST, BIST_SANAYI), "EQ:GARAN": (BIST, BIST_BANKA), "US:AAPL": (DUNYA, DUNYA_SANAYI), "US:JPM": (DUNYA, DUNYA_TABLO, DUNYA_BANKA), "INT:SAP.DE": (DUNYA, DUNYA_TABLO, DUNYA_SANAYI),
    "INT:7203.T": (DUNYA, DUNYA_TABLO, DUNYA_SANAYI), "INT:HSBA.L": (DUNYA, DUNYA_TABLO, DUNYA_BANKA), "IDX:XU100": (ENDEKS, XU100), "W:SPX": (ENDEKS,), "W:DAX": (ENDEKS,),
}


# --- çocuk süreç: ekranları çalıştırır, yerleri okur -------------------------------------------------------------------
def _hepsi(kod: str) -> dict:
    return {k: v for s in KODLAR[kod] for k, v in s.items()}


def _bloklar(bs):
    for b in bs or ():
        if isinstance(b, list):
            yield from _bloklar(b)
        elif b and (b.get("t") in ("row", "stack") or b.get("blocks")):
            yield from _bloklar(b.get("blocks"))
        elif b:
            yield b


def _deger(x):
    return x.get("v") if isinstance(x, dict) else x


def _benim(satir: dict, sym: str, kod: str) -> bool:
    """Satır bu sembolün mü? Yabancı hissede aynı kod başka borsada da olabilir; satırda sembol yazıyorsa o belirler."""
    q = [x["sym"] for x in satir.values() if isinstance(x, dict) and x.get("sym")] + [satir[k] for k in ("sym",) if satir.get(k)]
    return sym in q if q else _deger(satir.get("code")) == kod


def _oku(r: dict, yer: str, sym: str) -> list:
    """Ekran sonucunda bir yerdeki sayılar; yer yoksa boş liste."""
    kod, bl = sym.split(":", 1)[1], list(_bloklar(r.get("blocks")))
    if yer[0] == "@":
        return [(r.get("quote") or {}).get(yer[1:])]
    if yer[0] == "#":
        return [i.get(yer[1:]) for b in bl if b["t"] == "tree" for i in b["items"] if i.get("sym") == sym]
    if yer[0] == "$":
        g = next((b for b in bl if b["t"] == "line" or b.get("mod") == "gp"), None)
        return [(g["data"]["c"] if g["t"] == "custom" else g["series"][0]["v"])[-1]] if g else []
    if yer[0] == ":":
        alt = yer.endswith("~")
        return [_deger(i.get("s" if alt else "v")) for b in bl if b["t"] in ("tiles", "kv") for i in b["items"] if i and _deger(i.get("k")) == yer[1:len(yer) - alt]]
    baslik, ad, sutun = re.fullmatch(r"(?:/([^\[]+?))?(?:\[(.+)\])?\.(\w+)", yer).groups()
    tb = [b for b in bl if b["t"] == "table" and any(c["id"] == sutun for c in b["cols"]) and (not baslik or b.get("title") == baslik)]
    if ad and ad.isdigit():
        return [_deger(b["rows"][int(ad) - 1].get(sutun)) for b in tb if len(b["rows"]) >= int(ad)]
    if ad:
        return [_deger(x.get(sutun)) for b in tb for x in b["rows"] if _deger(x.get(b["cols"][0]["id"])) == ad]
    return [_deger(x.get(sutun)) for b in tb for x in b["rows"] if _benim(x, sym, kod)]


def _hazirla(seans: bool) -> dict:
    """Sınanan kodlar bir izleme listesine ve bir portföye girer. seans: BIST kotasyonları bugünün, bülten ve fotoğraf dünün."""
    import random
    import time
    from bt.core.db import mdb, udb
    from bt.model import inst
    simdi = time.time()
    yerli = [s for s in KODLAR if s[:3] in ("EQ:", "IDX")]
    udb.many("INSERT INTO watch(id,name,ord,syms) VALUES(?,?,9,?)", [(77, "Yerli", ",".join(yerli)), (78, "Yabancı", ",".join(s for s in KODLAR if s not in yerli))])          # karışık listede BIST'e özgü sütunlar gizlidir
    udb.ex("INSERT INTO pf(id,name,ccy,created) VALUES(77,'Tutarlılık','TRY',?)", simdi)
    for s in KODLAR:
        if s.split(":")[0] in ("EQ", "US", "INT"):
            d, c = mdb.tuples("SELECT d,c FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1 OFFSET 40", inst.iid(s))[0]
            udb.ex("INSERT INTO tx(pf,d,typ,sym,qty,px,ccy,fee,created) VALUES(77,?,'AL',?,10,?,?,0,?)", d, s, c, inst.get(s).get("ccy") or "TRY", simdi)
    if seans:
        r = random.Random(5)
        for sym, px in mdb.tuples("SELECT q.sym,q.px FROM quotes q JOIN inst i ON i.sym=q.sym WHERE i.kind IN ('EQ','IDX') AND i.active=1"):
            n, lot = round(px * (1 + r.gauss(0.012, 0.015)), 2), r.randrange(10 ** 5, 10 ** 7)
            mdb.ex("UPDATE quotes SET prev=?,px=?,o=?,h=?,l=?,vol=?,val=?,ts=?,fetched=? WHERE sym=?", px, n, px, max(px, n) * 1.004, min(px, n) * 0.996, lot, lot * n, simdi - 60, simdi, sym)
    return {"pf": "77"}


def topla(an: str, seans: bool) -> None:
    from tests import ornek
    ornek.main(["kur", KUR])
    ornek.saat(an)
    from bt import fn
    from bt.fn._ortak import CCY
    from bt.fn._pazar import SIM
    from bt.fn._yabanci import para
    from bt.model import borsa, inst, market, metrics, yurtdisi
    fn.load_all()
    ek = _hazirla(seans)
    ek["cols"] = ",".join(list(market.TECH) + list(metrics.CAT))
    out, bellek = {}, {}
    for sym in KODLAR:
        r, k = inst.get(sym), sym.split(":", 1)[1]
        a = dict(ek, s=sym, k=k, sec="", m="", l="77" if sym[:3] in ("EQ:", "IDX") else "78", para=para(r.get("ccy") or "TRY"), birim=CCY.get(r.get("ccy") or "TRY"), pb=SIM.get(r.get("ccy") or "TRY", r.get("ccy")))
        if sym.split(":")[0] in ("EQ", "US", "INT"):
            a["m"] = borsa.of(r).id
            a["sec"] = (market.snap(True)[1] if a["m"] == "TR" else yurtdisi.snap(a["m"])[1])[k]["sector"]
        yerler = {y for v in _hepsi(sym).values() for y in v.split(" | ")}
        q = out[sym] = {"_": a}
        for y in sorted(yerler):
            ad, yer = re.fullmatch(r"([^@#$:./\[]+)(.+)", y).groups()
            kod, p = EKRAN[ad]
            p = {x: v.format(**a) for x, v in p.items()}
            z = (kod, json.dumps(p, sort_keys=True))
            if z not in bellek:
                bellek[z] = fn.run(kod, p)
            e = bellek[z].get("error")
            q[y] = str(e.get("msg")) if e else _oku(bellek[z], yer.rstrip("<>?").format(**a), sym)
    print("\n@@" + json.dumps({"q": out, "b": _toplamlar(fn.run, seans)}, ensure_ascii=False, default=str))


def _toplamlar(run, seans: bool) -> dict:
    """Borsa başına toplam değer (kendi parasıyla), medyan F/K, temettü verimi ve 200 günlük ortalamasının üstündeki hisselerin oranı: sayının geçtiği her yerden.
    MKT'nin sektörleri ayrıca toplanır. Borsa İstanbul'da seans sürerken BRD son kapanışın oranını gösterir, günü başlığındadır; o anda karşılaştırılmaz."""
    from bt.core import tr
    from bt.fn._pazar import usd
    from bt.model import borsa
    tablo = lambda r, k: [x for b in _bloklar(r.get("blocks")) if b["t"] == "table" and any(c["id"] == k for c in b["cols"]) for x in b["rows"]]
    kutular = lambda r: {_deger(k["k"]): k for y in _bloklar(r.get("blocks")) if y["t"] in ("tiles", "kv") for k in y["items"] if k}
    oran = lambda fn, i: _deger(kutular(run(fn, {"m": i})).get("200 gün ort. üstünde", {}).get("v"))
    yazi = lambda t: float(t.replace(".", "").replace(",", "."))
    bors = {x["id"]: x for x in tablo(run("BORS", {}), "yk")}
    ulke = {_deger(x["ad"]): x for x in tablo(run("WECO", {"v": "borsa"}), "o")}
    out = {}
    for i, x in bors.items():
        if not x.get("mcap"):
            continue
        b, r = borsa.get(i), run("MKT", {"m": i})
        kutu, sek, u = {_deger(k["k"]): k["v"] for y in _bloklar(r["blocks"]) if y["t"] == "tiles" for k in y["items"] if k}, tablo(r, "up"), ulke.get(b.country) or {}
        dolar = usd(b.ccy)
        out[i] = {"piyasa değeri": {"MKT": kutu.get("Piyasa değeri"), "MKT sektörleri": sum(k["mcap"] or 0 for k in sek), "BORS": x["mcap"] / dolar, "WECO": _deger(u.get("mcap")) and _deger(u["mcap"]) / dolar},
                  "F/K medyanı": {"MKT": kutu.get("Medyan F/K"), "BORS": x["fk"], "WECO": u.get("fk")}, "temettü verimi": {"BORS": x["dy"], "WECO": u.get("dy")}}
        eqs = re.search(r"piyasa ([\d.,]+)x", str(kutular(run("EQS", {"m": i})).get("Medyan F/K", {}).get("s")))
        out[i]["F/K medyanı, EQS'in yazdığı"] = {"MKT": yazi(tr.fmt(kutu["Medyan F/K"], 1)), "EQS": yazi(eqs.group(1)) if eqs else None}
        if x["p200"] is not None:
            out[i]["200 gün üstü"] = dict({"MKT": kutu.get("200 gün ort. üstünde"), "BORS": x["p200"]}, **{k: oran(k, i) for k in ("TOP", "BRD") if k == "TOP" or not (seans and i == "TR")})
    return out


# --- karşılaştırma ---------------------------------------------------------------------------------------------------
def _sayi(x):
    """(değer, okuma payı): yazıya gömülü sayıda son basamağın yarısı kadar oynama vardır."""
    if isinstance(x, (int, float)):
        return float(x), 0.0
    m = re.search(r"([−+-]?)%?(\d[\d.]*)(?:,(\d+))?", x or "")
    if not m:
        return None, 0.0
    v = float(m.group(2).replace(".", "") + "." + (m.group(3) or "0"))
    return (-v if m.group(1) in ("−", "-") else v), 0.5 * 10 ** -len(m.group(3) or "") * 1.001


def farklar(q: dict, nicelikler: dict) -> list:
    """Bir sembolde birbirini tutmayan büyüklükler ve boş ya da bulunamayan yerler."""
    out, px = [], (q.get("DES@px") or [None])[0]
    for ad, yerler in nicelikler.items():
        g = []
        for y in yerler.split(" | "):
            vs = q[y]
            if isinstance(vs, str):
                out.append(f"{ad}: {y} açılmadı: {vs}")
                continue
            if not vs and y[-1] == "?":
                continue
            if not vs or any(v is None for v in vs):
                out.append(f"{ad}: {y} " + ("boş" if vs else "bulunamadı"))
                continue
            for v in vs:
                if ad in ("sektör", "sanayi kolu"):
                    g.append((v, 0, y))
                    continue
                s, pay = _sayi(v)
                if s is not None and y[-1] == ">":
                    s = 100 * (px / s - 1)
                elif s is not None and y[-1] == "<":
                    s = 100 * (s / px - 1)
                g.append((s if s is not None else v, pay, y))
        if not g:
            continue
        esas = next((x for x in g if not x[1]), g[0])
        for v, pay, y in g:
            if isinstance(v, str) or isinstance(esas[0], str):
                ayni = v == esas[0]
            else:
                ayni = abs(v - esas[0]) <= max(pay, 2e-4 * abs(esas[0]), 1e-3 if abs(esas[0]) < 1000 else 0) or v in (round(esas[0], 2), round(esas[0], 1))          # ekranda zaten yuvarlanmış yazılan
            if not ayni:
                out.append(f"{ad}: {esas[2]} {esas[0]!r}, {y} {v!r}")
    return out


class Tutarlilik(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kok = tempfile.mkdtemp(prefix="bt-test-")
        cls.is_ = {}
        for i, (ad, (an, seans)) in enumerate(ANLAR.items()):
            d = os.path.join(cls.kok, f"bt-test-{i}")
            os.mkdir(d)
            env = dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8")
            kod = f"from tests import test_tutarlilik as t; t.topla({an!r}, {seans!r})"
            cls.is_[ad] = subprocess.Popen([sys.executable, "-W", "ignore", "-c", kod], cwd=KOK, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        cls.veri = {}
        for ad, p in cls.is_.items():
            metin = p.communicate(timeout=1800)[0]
            i = metin.rfind("\n@@")
            if i < 0:
                raise AssertionError(metin[-4000:])
            cls.veri[ad] = json.loads(metin[i + 3:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.kok, True)

    def test_ayni_sayi(self):
        for an, x in self.veri.items():
            for sym in KODLAR:
                with self.subTest(an=an, sembol=sym):
                    self.assertEqual(farklar(x["q"][sym], _hepsi(sym)), [])

    def test_borsa_toplamlari(self):
        for an, x in self.veri.items():
            self.assertGreaterEqual(set(x["b"]), {"TR", "US", "DE", "GB", "JP"})
            for i, g in x["b"].items():
                for ad, yer in g.items():
                    v = [k for k in yer.values() if k is not None]
                    with self.subTest(an=an, borsa=i, nicelik=ad):
                        self.assertGreater(len(v), 1, yer)
                        self.assertLess(max(v) - min(v), 1e-6 * max(abs(max(v)), 1), yer)


if __name__ == "__main__":
    unittest.main()
