-- Migracja 0089: nieobecności na liście płac i raport ZUS RSA (etap E3e).
--
-- Oświadczenie `lista_plac.nieobecnosci` dostaje drugą wartość 'wystepuja'.
-- SQLite nie zmienia CHECK-a w miejscu, więc tabela `lista_plac` jest
-- przebudowywana (wzorzec jak w 0084): te same kolumny, ograniczenia i indeks,
-- inne tylko dopuszczalne wartości oświadczenia. Kopiowanie zachowuje id, więc
-- `pozycja_listy_plac` i wiązania KPiR/dekret wskazują te same wiersze.
--
-- `nieobecnosc_listy_plac` to nieobecność jednej umowy w jednej liście: okres
-- od–do w miesiącu należności, liczba dni, kwota wynagrodzenia za czas
-- niezdolności do pracy wypłacona przez płatnika (kod świadczenia 331, RSA
-- III.B p2). Wiąże się z (lista, umowa), nie z pozycją, bo nieobecność jest
-- wpisywana PRZED pozycją: jej kwota wchodzi do liczenia pozycji.
--
-- Kwota jest TEKSTEM z liczbą dziesiętną, jak w całym programie.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE lista_plac_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    miesiac_naleznosci TEXT NOT NULL
        CHECK (date(miesiac_naleznosci || '-01') IS (miesiac_naleznosci || '-01')),

    data_wyplaty TEXT NOT NULL CHECK (date(data_wyplaty) IS data_wyplaty),

    numer TEXT NOT NULL DEFAULT '',

    status TEXT NOT NULL DEFAULT 'roboczy' CHECK (status IN ('roboczy', 'zatwierdzona')),

    -- 'brak': lista bez nieobecności (nie wolno dopisać nieobecności).
    -- 'wystepuja': nieobecności są wpisywane przy listach i muszą mieć pozycję.
    nieobecnosci TEXT NOT NULL CHECK (nieobecnosci IN ('brak', 'wystepuja')),

    kpir_wpis_pracownikow_id INTEGER REFERENCES kpir_wpis (id),
    kpir_wpis_zlecenia_id INTEGER REFERENCES kpir_wpis (id)
        CHECK (kpir_wpis_zlecenia_id IS NULL OR dekret_id IS NULL),
    dekret_id INTEGER REFERENCES dekret (id),

    zatwierdzono_dnia TEXT
        CHECK (zatwierdzono_dnia IS NULL OR date(zatwierdzono_dnia) IS zatwierdzono_dnia),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK (kpir_wpis_pracownikow_id IS NULL OR dekret_id IS NULL)
);

INSERT INTO lista_plac_nowa (
    id, miesiac_naleznosci, data_wyplaty, numer, status, nieobecnosci,
    kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id, dekret_id, zatwierdzono_dnia,
    utworzono_ts, entity_id
)
SELECT
    id, miesiac_naleznosci, data_wyplaty, numer, status, nieobecnosci,
    kpir_wpis_pracownikow_id, kpir_wpis_zlecenia_id, dekret_id, zatwierdzono_dnia,
    utworzono_ts, entity_id
FROM lista_plac;

DROP TABLE lista_plac;
ALTER TABLE lista_plac_nowa RENAME TO lista_plac;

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

CREATE TABLE IF NOT EXISTS nieobecnosc_listy_plac (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Kod świadczenia/przerwy z raportu RSA. Dziś jedyny obsługiwany: 331,
    -- wynagrodzenie za czas niezdolności do pracy z powodu choroby, finansowane
    -- ze środków pracodawcy. Zasiłki ZUS (313, 314) czekają na swoją warstwę.
    kod_swiadczenia TEXT NOT NULL CHECK (kod_swiadczenia IN ('331')),

    okres_od TEXT NOT NULL CHECK (date(okres_od) IS okres_od),
    okres_do TEXT NOT NULL CHECK (date(okres_do) IS okres_do),

    -- Liczba dni zasiłkowych z RSA III.B p5 (1–999).
    liczba_dni INTEGER NOT NULL CHECK (liczba_dni BETWEEN 1 AND 999),

    -- Wynagrodzenie wypłacone za te dni (RSA III.B p6), tekst dziesiętny.
    kwota TEXT NOT NULL,

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK (okres_do >= okres_od)
);

CREATE INDEX IF NOT EXISTS idx_nieobecnosc_listy_plac_umowa
    ON nieobecnosc_listy_plac (lista_plac_id, umowa_placowa_id);

CREATE TRIGGER IF NOT EXISTS trg_nieobecnosc_listy_plac_entity_id
AFTER INSERT ON nieobecnosc_listy_plac
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nieobecnosc_listy_plac
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
