-- Migracja 0003: — KPIR 19 kolumn (Dz.U. 2025 poz. 1299), remanent,
-- zamknięcie miesiąca, ewidencja środków trwałych i WNiP.
--
-- Kwoty jako TEXT (reprezentacja Decimal, np. "1234.56"): test architektury odrzuca
-- float w modułach domenowych. SQLite nie ma natywnego Decimal;
-- konwersja Decimal<->TEXT na granicy Pythona (kpir/model.py), nigdy
-- REAL/float w tych tabelach.
--
-- Zasada audytu: żadnych UPDATE/DELETE na zaksięgowanych
-- wpisach poza jedynym, wąskim wyjątkiem — uzupełnieniem kol. 3 (nr KSeF)
-- w zamkniętym miesiącu (kpir/zamkniecie.py:uzupelnij_nr_ksef).

CREATE TABLE IF NOT EXISTS kpir_wpis (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL,
    lp INTEGER NOT NULL,
    miesiac TEXT NOT NULL,              -- 'YYYY-MM', okres księgowy wpisu
    data_zdarzenia TEXT NOT NULL,       -- 'YYYY-MM-DD'
    kol3_nr_ksef TEXT,
    kol4_nr_dowodu TEXT,
    kol5_id_podatkowy_kraj TEXT,
    kol6_nazwa TEXT,
    kol7_adres TEXT,
    kol8_opis TEXT NOT NULL,
    kol9_wartosc_sprzedanych_towarow TEXT NOT NULL DEFAULT '0',
    kol10_pozostale_przychody TEXT NOT NULL DEFAULT '0',
    kol11_razem_przychod TEXT NOT NULL DEFAULT '0',
    kol12_zakup_towarow TEXT NOT NULL DEFAULT '0',
    kol13_koszty_uboczne_zakupu TEXT NOT NULL DEFAULT '0',
    kol14_wynagrodzenia TEXT NOT NULL DEFAULT '0',
    kol15_pozostale_wydatki TEXT NOT NULL DEFAULT '0',
    kol16_razem_wydatki TEXT NOT NULL DEFAULT '0',
    kol17_wolna TEXT,
    kol18_koszty_br TEXT NOT NULL DEFAULT '0',
    kol19_uwagi TEXT,
    zrodlo_typ TEXT NOT NULL CHECK (
        zrodlo_typ IN (
            'remanent_poczatkowy',
            'faktura_zakupu',
            'faktura_sprzedazy',
            'dowod_wewnetrzny',
            'odpis_amortyzacyjny'
        )
    ),
    zrodlo_id INTEGER,
    miesiac_zamkniety INTEGER NOT NULL DEFAULT 0 CHECK (miesiac_zamkniety IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (rok, lp)
);

CREATE INDEX IF NOT EXISTS idx_kpir_wpis_miesiac ON kpir_wpis (miesiac);
CREATE INDEX IF NOT EXISTS idx_kpir_wpis_zrodlo ON kpir_wpis (zrodlo_typ, zrodlo_id);

-- Remanent: pozycja 1 księgi. Osobna tabela do
-- przechowania metadanych spisu (data, ścieżka dokumentu do podpisu
-- właściciela) obok samego wpisu w kpir_wpis (kol19_uwagi niesie wartość
-- opisowo, ale remanent_kpir_wpis_id wiąże oba rekordy jednoznacznie).
CREATE TABLE IF NOT EXISTS remanent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL,
    typ TEXT NOT NULL DEFAULT 'poczatkowy' CHECK (typ IN ('poczatkowy', 'koncowy')),
    data TEXT NOT NULL,
    wartosc TEXT NOT NULL,
    sciezka_dokumentu TEXT,
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (rok, typ)
);

CREATE TABLE IF NOT EXISTS zamkniecie_miesiaca (
    okres TEXT PRIMARY KEY,             -- 'YYYY-MM'
    zamknieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    suma_kontrolna_kpir TEXT,
    zaliczka_pit TEXT,
    skladka_zdrowotna TEXT
);

-- Środki trwałe i WNiP: ewidencja OSOBNA od remanentu (
-- "środki trwałe NIE wchodzą do spisu z natury").
CREATE TABLE IF NOT EXISTS srodek_trwaly (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL,
    kst TEXT NOT NULL,
    data_przyjecia TEXT NOT NULL,
    wartosc_poczatkowa TEXT NOT NULL,
    metoda_amortyzacji TEXT NOT NULL DEFAULT 'liniowa' CHECK (metoda_amortyzacji = 'liniowa'),
    stawka_amortyzacji_roczna TEXT NOT NULL,  -- np. '0.20' = 20%/rok
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS odpis_amortyzacyjny (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
    miesiac TEXT NOT NULL,              -- 'YYYY-MM'
    kwota TEXT NOT NULL,
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (srodek_trwaly_id, miesiac)
);
