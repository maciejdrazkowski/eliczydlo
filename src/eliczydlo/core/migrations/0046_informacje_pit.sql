-- Migracja 0046 — informacje od płatników do zeznania PIT-37.
--
-- POWÓD. Program liczył wyłącznie podatek z działalności (PIT-36L,
-- podatek liniowy). Dochody spoza firmy — etat, emerytura albo renta,
-- zasiłek chorobowy wypłacony przez ZUS — idą do osobnego zeznania ze
-- skali (art. 45 ust. 1 ustawy o PIT; dochodu liniowego nie łączy się
-- ze skalą, art. 30c ust. 6 — sprawdzone w ELI, Dz.U. 2026
-- poz. 592). Do tej migracji program nie miał gdzie zapisać kwot z
-- informacji od płatników, więc zestawienie do tamtego zeznania
-- powstawało poza programem.
--
-- ZAKRES. Jeden wiersz = jedna informacja od jednego płatnika za jeden
-- rok. Wszystkie kwoty przepisuje człowiek z dokumentu; tabela nie ma
-- wartości domyślnych dla kwot i nie przyjmuje pustych (NOT NULL), bo
-- program nie zna kosztów uzyskania ani zaliczki, których płatnik nie
-- wykazał. Wynik działalności NIE wchodzi do tej tabeli — idzie
-- wyłącznie do PIT-36L.
--
-- Kwoty jako TEKST, tak jak w `wplata` i `zlozenie`: `Decimal` w
-- Pythonie, bez binarnych artefaktów REAL.

BEGIN;

CREATE TABLE IF NOT EXISTS informacja_pit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Rok podatkowy, którego dotyczy informacja (nie rok jej otrzymania).
    rok INTEGER NOT NULL CHECK (rok >= 2000),
    -- Rodzaj dokumentu od płatnika, tak jak go nazywa formularz.
    rodzaj_informacji TEXT NOT NULL
        CHECK (rodzaj_informacji IN ('PIT-11', 'PIT-11A', 'PIT-40A')),
    platnik_nazwa TEXT NOT NULL CHECK (length(platnik_nazwa) > 0),
    platnik_nip TEXT NOT NULL CHECK (length(platnik_nip) = 10),
    -- Źródło przychodu, pod którym pozycja wchodzi do zestawienia PIT-37.
    zrodlo TEXT NOT NULL
        CHECK (zrodlo IN ('stosunek_pracy', 'emerytura_renta', 'inne_zrodla')),
    przychod TEXT NOT NULL
        CHECK (przychod GLOB '[0-9]*.[0-9][0-9]' AND przychod NOT GLOB '*[^0-9.]*' AND przychod NOT GLOB '*.*.*'),
    koszty_uzyskania TEXT NOT NULL
        CHECK (koszty_uzyskania GLOB '[0-9]*.[0-9][0-9]' AND koszty_uzyskania NOT GLOB '*[^0-9.]*' AND koszty_uzyskania NOT GLOB '*.*.*'),
    dochod TEXT NOT NULL
        CHECK (dochod GLOB '*[0-9].[0-9][0-9]' AND dochod NOT GLOB '*[^0-9.-]*'
               AND dochod NOT GLOB '*.*.*' AND dochod NOT GLOB '*?-*'),
    zaliczka TEXT NOT NULL
        CHECK (zaliczka GLOB '[0-9]*.[0-9][0-9]' AND zaliczka NOT GLOB '*[^0-9.]*' AND zaliczka NOT GLOB '*.*.*'),
    skladki_spoleczne TEXT NOT NULL
        CHECK (skladki_spoleczne GLOB '[0-9]*.[0-9][0-9]' AND skladki_spoleczne NOT GLOB '*[^0-9.]*' AND skladki_spoleczne NOT GLOB '*.*.*'),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_informacja_pit_rok
    ON informacja_pit (rok, zrodlo);

CREATE INDEX IF NOT EXISTS idx_informacja_pit_entity
    ON informacja_pit (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_informacja_pit_entity_id
AFTER INSERT ON informacja_pit
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE informacja_pit
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
