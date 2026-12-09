-- Migracja 0074: listy płac i ich pozycje (obliczenie i zapis, pakiet `place`).
--
-- `lista_plac` to dokument za jeden miesiąc należności: miesiąc, data wypłaty,
-- numer własny i status. Księgowanie (wpis KPiR albo dekret ksiąg handlowych)
-- dochodzi w kolejnej warstwie — kolumny `kpir_wpis_id` i `dekret_id` są tu
-- od razu, żeby później nie ruszać schematu; ograniczenie tabelowe pilnuje,
-- że lista trafia do JEDNEGO toru ksiąg, nigdy do obu naraz.
--
-- Oświadczenie `nieobecnosci` ma dziś jedną dopuszczalną wartość: 'brak'.
-- Nieobecności, wynagrodzenie chorobowe i zasiłki (raport RSA) są poza
-- zakresem programu, więc lista z nieobecnościami nie może powstać; CHECK
-- zostawia miejsce na kolejne wartości dopiero wtedy, gdy program zacznie
-- je liczyć, a odmowa usługi pozostaje czytelna wcześniej.
--
-- Każda kwota pozycji jest TEKSTEM z liczbą dziesiętną, jak kwoty w całym
-- programie: bez błędu zaokrąglenia binarnego. Kwoty zapisuje wyłącznie
-- `uslugi.place` w jednej transakcji z dziennikiem, po zaokrągleniach z
-- `place/obliczenia.py`, więc baza trzyma dokładnie to, co pokazuje wydruk.
--
-- `kod_tytulu` pozycji wypełnia się w CHWILI ZATWIERDZENIA listy: jeżeli
-- kod w umowie zmienił się między dodaniem pozycji a zatwierdzeniem, DRA
-- i PIT rozlicza się według kodu z dnia zatwierdzenia.
--
-- Uwaga składni: ograniczenia tabelowe (`CHECK (...)`, `UNIQUE (...)` bez
-- nazwy kolumny) stoją po wszystkich definicjach kolumn, bo SQLite nie
-- przyjmuje kolumny po ograniczeniu tabelowym.

BEGIN;

CREATE TABLE IF NOT EXISTS lista_plac (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Miesiąc należności w postaci RRRR-MM; `-01` doklejane w CHECK wymusza
    -- istniejący miesiąc (date('2026-13-01') nie jest datą).
    miesiac_naleznosci TEXT NOT NULL
        CHECK (date(miesiac_naleznosci || '-01') IS (miesiac_naleznosci || '-01')),

    data_wyplaty TEXT NOT NULL CHECK (date(data_wyplaty) IS data_wyplaty),

    numer TEXT NOT NULL DEFAULT '',

    status TEXT NOT NULL DEFAULT 'roboczy' CHECK (status IN ('roboczy', 'zatwierdzona')),

    nieobecnosci TEXT NOT NULL CHECK (nieobecnosci IN ('brak')),

    -- Wiązania księgowe ustawiane w warstwie księgowania; CHECK niżej
    -- zakazuje obu naraz.
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    dekret_id INTEGER REFERENCES dekret (id),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK (kpir_wpis_id IS NULL OR dekret_id IS NULL)
);

CREATE INDEX IF NOT EXISTS idx_lista_plac_miesiac
    ON lista_plac (miesiac_naleznosci, data_wyplaty);

CREATE TRIGGER IF NOT EXISTS trg_lista_plac_entity_id
AFTER INSERT ON lista_plac
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE lista_plac
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Pozycja listy: jedna umowa i jej brutto plus KWOTY WYNIKU z liczenia
-- (`place/obliczenia.py`), wszystkie po zaokrągleniach. Umowa zapisana
-- w pozycji nie jest kopiowana do dokumentu — pozycja wskazuje `umowa_placowa_id`,
-- a `kod_tytulu` przybija stan z dnia zatwierdzenia (NULL, dopóki lista
-- jest robocza).
CREATE TABLE IF NOT EXISTS pozycja_listy_plac (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),

    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    brutto TEXT NOT NULL CHECK (brutto <> '' AND brutto NOT GLOB '*[^0-9.]*'),

    podstawa_spoeczna TEXT NOT NULL
        CHECK (podstawa_spoeczna <> '' AND podstawa_spoeczna NOT GLOB '*[^0-9.]*'),
    emerytalne_ubezpieczonego TEXT NOT NULL
        CHECK (emerytalne_ubezpieczonego <> '' AND emerytalne_ubezpieczonego NOT GLOB '*[^0-9.]*'),
    rentowe_ubezpieczonego TEXT NOT NULL
        CHECK (rentowe_ubezpieczonego <> '' AND rentowe_ubezpieczonego NOT GLOB '*[^0-9.]*'),
    chorobowe_ubezpieczonego TEXT NOT NULL
        CHECK (chorobowe_ubezpieczonego <> '' AND chorobowe_ubezpieczonego NOT GLOB '*[^0-9.]*'),
    podstawa_zdrowotnej TEXT NOT NULL
        CHECK (podstawa_zdrowotnej <> '' AND podstawa_zdrowotnej NOT GLOB '*[^0-9.]*'),
    zdrowotna TEXT NOT NULL
        CHECK (zdrowotna <> '' AND zdrowotna NOT GLOB '*[^0-9.]*'),
    kup TEXT NOT NULL CHECK (kup <> '' AND kup NOT GLOB '*[^0-9.]*'),
    podstawa_pit TEXT NOT NULL
        CHECK (podstawa_pit <> '' AND podstawa_pit NOT GLOB '*[^0-9.]*'),
    zaliczka TEXT NOT NULL CHECK (zaliczka <> '' AND zaliczka NOT GLOB '*[^0-9.]*'),
    netto TEXT NOT NULL CHECK (netto <> '' AND netto NOT GLOB '*[^0-9.]*'),

    emerytalne_platnika TEXT NOT NULL
        CHECK (emerytalne_platnika <> '' AND emerytalne_platnika NOT GLOB '*[^0-9.]*'),
    rentowe_platnika TEXT NOT NULL
        CHECK (rentowe_platnika <> '' AND rentowe_platnika NOT GLOB '*[^0-9.]*'),
    wypadkowe_platnika TEXT NOT NULL
        CHECK (wypadkowe_platnika <> '' AND wypadkowe_platnika NOT GLOB '*[^0-9.]*'),
    fp_fs TEXT NOT NULL CHECK (fp_fs <> '' AND fp_fs NOT GLOB '*[^0-9.]*'),
    fgsp TEXT NOT NULL CHECK (fgsp <> '' AND fgsp NOT GLOB '*[^0-9.]*'),
    koszt_pracodawcy TEXT NOT NULL
        CHECK (koszt_pracodawcy <> '' AND koszt_pracodawcy NOT GLOB '*[^0-9.]*'),

    -- Wypełnia zatwierdzenie listy (kod z umowy w dniu zatwierdzenia).
    kod_tytulu TEXT
        CHECK (kod_tytulu IS NULL OR kod_tytulu GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Jedna pozycja na umowę w jednej liście: druga byłaby podwójnym liczeniem
    -- tej samej umowy za ten sam miesiąc.
    UNIQUE (lista_plac_id, umowa_placowa_id)
);

CREATE INDEX IF NOT EXISTS idx_pozycja_listy_plac_umowa
    ON pozycja_listy_plac (umowa_placowa_id, lista_plac_id);

CREATE TRIGGER IF NOT EXISTS trg_pozycja_listy_plac_entity_id
AFTER INSERT ON pozycja_listy_plac
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pozycja_listy_plac
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
