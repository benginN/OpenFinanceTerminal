"""Veritabanı şemaları. Yeni sürüm listenin sonuna eklenir, eskisi değiştirilmez. Adım SQL metni ya da bağlantı alan bir işlevdir."""
from . import tr


def _kap_text(c) -> None:
    """KAP başlıklarında “?” olarak saklanmış kesme işareti, tırnak ve çizgiler."""
    for i, t, s, fold in c.execute("SELECT idx,title,summary,fold FROM kap WHERE title LIKE '%?%' OR summary LIKE '%?%'").fetchall():
        a, b = tr.mend(t), tr.mend(s)
        if (a, b) != (t, s):
            c.execute("UPDATE kap SET title=?, summary=?, fold=? WHERE idx=?", (a, b, (fold or "").replace(tr.fold(t or ""), tr.fold(a)).replace(tr.fold(s or ""), tr.fold(b)), i))


MARKET = [
    """
    CREATE TABLE inst(
      id INTEGER PRIMARY KEY, sym TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, code TEXT NOT NULL,
      name TEXT, ccy TEXT, grp TEXT, sector TEXT, isin TEXT, first_d INTEGER, last_d INTEGER,
      active INTEGER NOT NULL DEFAULT 1, meta TEXT, fold TEXT);
    CREATE INDEX inst_kind ON inst(kind, code);

    CREATE TABLE bars(
      inst INTEGER NOT NULL, d INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL NOT NULL,
      v REAL, val REAL, src INTEGER NOT NULL, PRIMARY KEY(inst, d)) WITHOUT ROWID;
    CREATE INDEX bars_d ON bars(d, inst);
    CREATE TABLE wbars(
      inst INTEGER NOT NULL, d INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL NOT NULL,
      v REAL, val REAL, src INTEGER NOT NULL, PRIMARY KEY(inst, d)) WITHOUT ROWID;

    CREATE TABLE bist(
      inst INTEGER NOT NULL, d INTEGER NOT NULL, prev REAL, vwap REAL, trades INTEGER,
      ss_val REAL, ss_vol REAL, open_val REAL, close_val REAL, block_val REAL, ref REAL,
      flags TEXT, PRIMARY KEY(inst, d)) WITHOUT ROWID;

    CREATE TABLE members(idx TEXT NOT NULL, code TEXT NOT NULL, d0 INTEGER NOT NULL, d1 INTEGER, PRIMARY KEY(idx, code, d0)) WITHOUT ROWID;
    CREATE INDEX members_code ON members(code);

    CREATE TABLE ca(
      id INTEGER PRIMARY KEY, code TEXT NOT NULL, d INTEGER NOT NULL, typ TEXT NOT NULL,
      paid REAL, bonus REAL, cash REAL, cash_net REAL, price REAL, cap0 REAL, cap1 REAL,
      factor REAL, descr TEXT, src TEXT, raw TEXT, UNIQUE(code, d, typ));
    CREATE INDEX ca_d ON ca(d);

    CREATE TABLE fin(
      code TEXT NOT NULL, period INTEGER NOT NULL, grp TEXT NOT NULL, n INTEGER, data BLOB NOT NULL,
      fetched REAL, PRIMARY KEY(code, period)) WITHOUT ROWID;
    CREATE TABLE fin_items(grp TEXT NOT NULL, item TEXT NOT NULL, ord INTEGER, tr TEXT, en TEXT, PRIMARY KEY(grp, item)) WITHOUT ROWID;
    CREATE TABLE fin_state(code TEXT PRIMARY KEY, grp TEXT, last_try REAL, last_ok REAL, last_period INTEGER, first_period INTEGER, err TEXT, stale INTEGER DEFAULT 0);

    CREATE TABLE kap(
      idx INTEGER PRIMARY KEY, ts TEXT NOT NULL, d INTEGER NOT NULL, title TEXT, subject TEXT, summary TEXT,
      cls TEXT, typ TEXT, cat TEXT, codes TEXT, related TEXT, late INTEGER, attach INTEGER, year INTEGER, period TEXT, fold TEXT);
    CREATE INDEX kap_d ON kap(d, idx);
    CREATE TABLE kap_sym(code TEXT NOT NULL, idx INTEGER NOT NULL, PRIMARY KEY(code, idx)) WITHOUT ROWID;
    CREATE TABLE kap_days(d INTEGER PRIMARY KEY, n INTEGER, fetched REAL);

    CREATE TABLE series(id TEXT PRIMARY KEY, name TEXT, unit TEXT, freq TEXT, src TEXT, grp TEXT, last_d INTEGER, updated REAL, meta TEXT);
    CREATE TABLE obs(id TEXT NOT NULL, d INTEGER NOT NULL, v REAL NOT NULL, PRIMARY KEY(id, d)) WITHOUT ROWID;

    CREATE TABLE quotes(
      sym TEXT PRIMARY KEY, px REAL, prev REAL, o REAL, h REAL, l REAL, vol REAL, val REAL, bid REAL, ask REAL,
      ts REAL, fetched REAL, src TEXT, delay INTEGER, extra TEXT) WITHOUT ROWID;

    CREATE TABLE yab(code TEXT NOT NULL, d INTEGER NOT NULL, ratio REAL NOT NULL, PRIMARY KEY(code, d)) WITHOUT ROWID;
    CREATE TABLE target(code TEXT NOT NULL, d INTEGER NOT NULL, rec TEXT, px REAL, upside REAL, src TEXT, PRIMARY KEY(code, d, src)) WITHOUT ROWID;

    CREATE TABLE viop(
      d INTEGER NOT NULL, code TEXT NOT NULL, typ TEXT, cls TEXT, und TEXT, expiry INTEGER, cp TEXT, strike REAL,
      settle REAL, prev REAL, o REAL, l REAL, h REAL, c REAL, vwap REAL, val REAL, vol REAL, trades INTEGER,
      oi REAL, oi_chg REAL, PRIMARY KEY(d, code)) WITHOUT ROWID;
    CREATE INDEX viop_code ON viop(code, d);

    CREATE TABLE ttb(
      d INTEGER NOT NULL, isin TEXT NOT NULL, code TEXT, market TEXT, ccy TEXT, dtm INTEGER, px REAL, yld REAL,
      cyld REAL, val REAL, trades INTEGER, PRIMARY KEY(d, isin, market)) WITHOUT ROWID;

    CREATE TABLE funds(
      code TEXT PRIMARY KEY, name TEXT, typ TEXT, cat TEXT, risk INTEGER, r1m REAL, r3m REAL, r6m REAL, ytd REAL,
      r1y REAL, r3y REAL, r5y REAL, px REAL, day REAL, size REAL, investors INTEGER, share REAL, rank INTEGER, rank_n INTEGER,
      fold TEXT, updated REAL, detail_at REAL) WITHOUT ROWID;

    CREATE TABLE snap(code TEXT PRIMARY KEY, d INTEGER, data TEXT NOT NULL) WITHOUT ROWID;

    CREATE TABLE kv(k TEXT PRIMARY KEY, v BLOB NOT NULL, fetched REAL NOT NULL, as_of TEXT, src TEXT) WITHOUT ROWID;
    CREATE TABLE files(src TEXT NOT NULL, d INTEGER NOT NULL, status TEXT NOT NULL, rows INTEGER, sha TEXT, fetched REAL, PRIMARY KEY(src, d)) WITHOUT ROWID;
    CREATE TABLE health(
      src TEXT PRIMARY KEY, last_try REAL, last_ok REAL, last_err REAL, kind TEXT, msg TEXT, fails INTEGER DEFAULT 0,
      oks INTEGER DEFAULT 0, errs INTEGER DEFAULT 0, ms REAL, as_of TEXT) WITHOUT ROWID;
    CREATE TABLE breaker(host TEXT PRIMARY KEY, fails INTEGER, open_until REAL, reason TEXT, trips INTEGER) WITHOUT ROWID;
    CREATE TABLE jobs(
      name TEXT PRIMARY KEY, last_start REAL, last_end REAL, last_ok REAL, status TEXT, msg TEXT, runs INTEGER DEFAULT 0,
      fails INTEGER DEFAULT 0, next_run REAL) WITHOUT ROWID;
    CREATE TABLE quarantine(id INTEGER PRIMARY KEY, at REAL, src TEXT, key TEXT, reason TEXT, data TEXT);
    """,
    _kap_text,
    "CREATE TABLE roll(sym TEXT NOT NULL, d INTEGER NOT NULL, prev REAL, PRIMARY KEY(sym, d)) WITHOUT ROWID;",
    """
    UPDATE ca SET typ=CASE typ WHEN '05' THEN 'BEDELSIZ+TEMETTU' WHEN '08' THEN 'BEDELLI+BEDELSIZ+TEMETTU' WHEN '98' THEN 'IKINCIL ARZ' ELSE 'BIRLESME' END
      WHERE typ IN ('05', '08', '91', '98');
    """,
    # Bir kâğıt aynı gün aynı pazarda ayrı valörlerle işlem görüyor (…_KESN_T0, …_KESN_T1); işlem kodu anahtara girmezse satırlar birbirini eziyor
    """
    CREATE TABLE ttb_yeni(
      d INTEGER NOT NULL, isin TEXT NOT NULL, code TEXT NOT NULL, market TEXT NOT NULL, ccy TEXT, dtm INTEGER, px REAL, yld REAL,
      cyld REAL, val REAL, trades INTEGER, PRIMARY KEY(d, isin, market, code)) WITHOUT ROWID;
    INSERT OR IGNORE INTO ttb_yeni SELECT d, isin, COALESCE(code, ''), COALESCE(market, ''), ccy, dtm, px, yld, cyld, val, trades FROM ttb;
    DROP TABLE ttb;
    ALTER TABLE ttb_yeni RENAME TO ttb;
    DELETE FROM files WHERE src='ttb';
    """,
    # Konsolide olmayan sigorta (2MEA) ve katılım bankası (3ABH) tabloları banka kalıbıyla yazılmıştı; doğru kalıpla yeniden iner
    """
    DELETE FROM fin WHERE grp='UFRS' AND (json_extract(data, '$."2MEA"') IS NOT NULL OR json_extract(data, '$."3ABH"') IS NOT NULL);
    UPDATE fin_state SET grp=NULL, last_ok=NULL, first_period=NULL, last_period=NULL, stale=1 WHERE grp='UFRS' AND code NOT IN (SELECT code FROM fin WHERE grp='UFRS');
    """,
    # Portföydeki tahvilin kirli değeri ve kuponu için: valör, işlemiş faiz, sonraki kupon günü, TÜFE'ye endekslide enflasyon katsayısı
    """
    ALTER TABLE ttb ADD COLUMN s INTEGER;
    ALTER TABLE ttb ADD COLUMN acc REAL;
    ALTER TABLE ttb ADD COLUMN kup INTEGER;
    ALTER TABLE ttb ADD COLUMN ratio REAL;
    CREATE INDEX ttb_isin ON ttb(isin, d);
    DELETE FROM files WHERE src='ttb';
    """,
    # Endeks geçmişinin kaynağı, borsanın kapalı olduğu bu günlere önceki kapanışı kopyalamış
    "DELETE FROM bars WHERE src=10 AND d IN (19990817, 19990818, 19990819, 19990820, 19990823, 19990824, 19990825, 20020104, 20130101, 20151128, 20161105, 20230208);",
    # Dünya hisseleri. wser: bir yıllık kapanışlar (d uint16, 2000 başından gün sayısı; c float32) ve hangi kaynağın bu kodu tanıdığı. wsnap: hesaplanmış göstergeler.
    # wprof: tanıtım yazısı. wfin: yabancı şirketin mali tabloları ve oranları. wca: temettü ve bölünme.
    """
    CREATE TABLE wser(inst INTEGER PRIMARY KEY, m TEXT NOT NULL, d BLOB, c BLOB, at REAL, cn INTEGER, yh INTEGER, tried REAL);
    CREATE INDEX wser_m ON wser(m);
    CREATE TABLE wsnap(inst INTEGER PRIMARY KEY, m TEXT NOT NULL, d INTEGER NOT NULL, data TEXT NOT NULL);
    CREATE INDEX wsnap_m ON wsnap(m);
    CREATE TABLE wprof(inst INTEGER PRIMARY KEY, data BLOB NOT NULL);
    CREATE TABLE wfin(inst INTEGER PRIMARY KEY, data BLOB, ratios TEXT, at REAL, err TEXT);
    CREATE TABLE wca(inst INTEGER NOT NULL, d INTEGER NOT NULL, typ TEXT NOT NULL, v REAL NOT NULL, PRIMARY KEY(inst, d, typ)) WITHOUT ROWID;
    CREATE INDEX inst_grp ON inst(kind, grp);
    """,
    # Tahvil faizinde kaynağın kaydı olmayan haftalara yazdığı sıfır (Portekiz 10 yıl, 25.12.2011–25.11.2012), 14.09.2014 haftasındaki −31,9'lar ve Avustralya 2 yılın 21.04.2025'teki 0,02'si; yenileri yazılırken ayıklanır (bars._yields)
    """
    DELETE FROM wbars WHERE src=3 AND inst IN (SELECT id FROM inst WHERE kind='RT') AND (c < -5 OR c = 0 AND inst IN (SELECT id FROM inst WHERE sym='RT:PT10Y'));
    DELETE FROM bars WHERE src=3 AND d=20250421 AND c < 0.05 AND inst IN (SELECT id FROM inst WHERE sym='RT:AU2Y');
    """,
    # Durum sayfasının 48 saatlik şeridi: saat (unix saniye / 3600) başına başarılı ve başarısız alım sayısı. src='' satırı programındır: ok, o saatte açık kaldığı dakika; err, bağlantı yokken başarısız olan alım
    "CREATE TABLE health_h(src TEXT NOT NULL, h INTEGER NOT NULL, ok INTEGER NOT NULL DEFAULT 0, err INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(src, h)) WITHOUT ROWID;",
    # odunc: Takasbank Ödünç Pay Piyasası, hisse ve gün başına bir satır. oran, lo, hi yıllık %; adet, tutar, n o gün kurulan sözleşmeler; acik, acik_tl gün sonunda geri verilmemiş ödünç.
    # nabiz: şirketin kendi bildirdiği aylık sayı. k ölçü, ay 202611; v ayın değeri, v0 geçen yılın aynı ayı, g şirketin yazdığı yıllık değişim, %; t, t0, tg yılbaşından o ayın sonuna toplamda aynıları; idx KAP bildirimi.
    """
    CREATE TABLE IF NOT EXISTS odunc(code TEXT NOT NULL, d INTEGER NOT NULL, oran REAL, lo REAL, hi REAL, adet REAL, tutar REAL, n INTEGER, acik REAL, acik_tl REAL, PRIMARY KEY(code, d)) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS odunc_d ON odunc(d);
    CREATE TABLE IF NOT EXISTS nabiz(code TEXT NOT NULL, k TEXT NOT NULL, ay INTEGER NOT NULL, v REAL, v0 REAL, g REAL, t REAL, t0 REAL, tg REAL, idx INTEGER, PRIMARY KEY(code, k, ay)) WITHOUT ROWID;
    """,
    # Haber başlıklarının arşivi: takvim günü başına tek satır (sıkıştırılmış JSON: [saat, akış, başlık, adres, tür, semboller]); haber_sym, şirketin hangi günlerde geçtiği
    """
    CREATE TABLE IF NOT EXISTS haber(d INTEGER PRIMARY KEY, n INTEGER NOT NULL, data BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS haber_sym(sym TEXT NOT NULL, d INTEGER NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(sym, d)) WITHOUT ROWID;
    DELETE FROM kv WHERE k IN ('news:cnbc', 'news:cnbcf', 'news:mw', 'news:wsj');
    """,
]

USER = [
    """
    CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT NOT NULL, at REAL NOT NULL) WITHOUT ROWID;
    CREATE TABLE watch(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, ord INTEGER DEFAULT 0, syms TEXT NOT NULL);
    CREATE TABLE pf(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, ccy TEXT NOT NULL DEFAULT 'TRY', note TEXT, created REAL);
    CREATE TABLE tx(
      id INTEGER PRIMARY KEY, pf INTEGER NOT NULL REFERENCES pf(id) ON DELETE CASCADE, d INTEGER NOT NULL, typ TEXT NOT NULL,
      sym TEXT, qty REAL, px REAL, ccy TEXT, fx REAL, fee REAL, tax REAL, amt REAL, note TEXT, batch TEXT, created REAL);
    CREATE INDEX tx_pf ON tx(pf, d, id);
    CREATE TABLE alerts(
      id INTEGER PRIMARY KEY, sym TEXT NOT NULL, field TEXT NOT NULL, op TEXT NOT NULL, value TEXT NOT NULL, note TEXT, active INTEGER DEFAULT 1,
      repeat INTEGER DEFAULT 0, created REAL, state TEXT, fired REAL);
    CREATE TABLE alert_log(id INTEGER PRIMARY KEY, alert INTEGER, at REAL, sym TEXT, msg TEXT, value REAL, seen INTEGER DEFAULT 0);
    CREATE TABLE notes(id INTEGER PRIMARY KEY, sym TEXT, title TEXT, body TEXT NOT NULL, tags TEXT, created REAL, updated REAL);
    CREATE INDEX notes_sym ON notes(sym);
    CREATE TABLE screens(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, spec TEXT NOT NULL, created REAL);
    """,
    # Dondurulmuş listeler: o günkü fiyatlarıyla saklanan hisseler (bt/model/donuk.py)
    """
    CREATE TABLE IF NOT EXISTS donuk(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, d INTEGER NOT NULL, at REAL NOT NULL, spec TEXT NOT NULL, items TEXT NOT NULL);
    """,
]
