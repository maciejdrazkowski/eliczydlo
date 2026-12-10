-- Migracja 0092, dwie rzeczy zasiłku płatnika:
--
-- 1. Kod 314 (zasiłek wypadkowy, ustawa wypadkowa art. 9 ust. 1: 100 % podstawy) wchodzi do
--    `nieobecnosc_zus_rsa`. SQLite nie zmienia CHECK przez ALTER, więc tabela jest przebudowywana
--    (ta sama procedura co w migracjach 0029 i 0084). Kolumny z migracji 0091 zostają bez zmian.
-- 2. Zasiłek wypłacony przez płatnika na pozycji listy płac (przychód z innych źródeł,
--    art. 20 ust. 2 i art. 32 ust. 1 ustawy o PIT, Dz.U. 2026 poz. 592). Zasiłek wchodzi do przychodu
--    i zaliczki PIT, nie do podstawy składek społecznych (art. 18 ust. 2 u.s.u.s.) ani zdrowotnej.
--    Kolumna jest 0 dla pozycji sprzed migracji, bo tamte listy nie niosły zasiłku.
--
-- Kwoty to tekst z liczbą dziesiętną, jak w całym programie.

BEGIN;

CREATE TABLE nieobecnosc_zus_rsa_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Miesiąc należności, tak jak w `lista_plac.miesiac_naleznosci` (RRRR-MM).
    miesiac_naleznosci TEXT NOT NULL CHECK (miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),

    -- Kod świadczenia/przerwy z RSA III.B p2: 313 (chorobowy) i 314 (wypadkowy), załącznik nr 24
    -- do rozporządzenia z 9.04.2026, Dz.U. 2026 poz. 518, część XI.
    kod_swiadczenia TEXT NOT NULL CHECK (kod_swiadczenia IN ('313', '314')),

    okres_od TEXT NOT NULL CHECK (date(okres_od) IS okres_od),
    okres_do TEXT NOT NULL CHECK (date(okres_do) IS okres_do),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    -- Dni zasiłkowe (III.B p5) i kwota (III.B p6), z migracji 0091.
    liczba_dni INTEGER CHECK (liczba_dni IS NULL OR liczba_dni BETWEEN 1 AND 30),
    kwota TEXT CHECK (kwota IS NULL OR kwota GLOB '[0-9]*'),

    CHECK (okres_do >= okres_od)
);

INSERT INTO nieobecnosc_zus_rsa_nowa (
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota
)
SELECT
    id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do,
    utworzono_ts, entity_id, liczba_dni, kwota
FROM nieobecnosc_zus_rsa;

DROP TABLE nieobecnosc_zus_rsa;

ALTER TABLE nieobecnosc_zus_rsa_nowa RENAME TO nieobecnosc_zus_rsa;

CREATE INDEX IF NOT EXISTS idx_nieobecnosc_zus_rsa_umowa
    ON nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci);

CREATE TRIGGER IF NOT EXISTS trg_nieobecnosc_zus_rsa_entity_id
AFTER INSERT ON nieobecnosc_zus_rsa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nieobecnosc_zus_rsa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE pozycja_listy_plac ADD COLUMN zasilek_platnika TEXT NOT NULL DEFAULT '0'
    CHECK (zasilek_platnika GLOB '[0-9]*');

COMMIT;
