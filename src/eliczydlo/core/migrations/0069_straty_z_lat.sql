-- Migracja 0069 — ewidencja strat z lat ubiegłych (art. 9 ust. 3 ustawy o PIT).
--
-- POWÓD. Program liczył PIT-36 i PIT-36L bez odliczenia straty z poprzednich
-- lat, więc podatnik z taką stratą płacił podatek zawyżony o jej wartość.
-- Ta migracja daje miejsce na stratę roku i na kwoty jej odliczenia w
-- kolejnych latach.
--
-- ZAKRES. Dwie tabele.
-- * `strata_z_lat`: jeden wiersz na rok powstania straty. Rok ma jeden wynik
--   działalności, więc jedna strata na rok. `pochodzenie` mówi, skąd strata:
--   'reczne' przepisana z zeznania albo 'ksiegi' wyliczona z zamkniętych
--   ksiąg roku. `odliczono_przed_programem` to kwota odliczona w zeznaniach
--   za lata sprzed roku, od którego program zna przepisy (2026); bez niej
--   program nie wiedziałby, ile straty zostało.
-- * `strata_odliczenie`: jeden wiersz na (strata, rok odliczenia).
--   `jednorazowe` = 1 oznacza odliczenie jednorazowe z art. 9 ust. 3 pkt 2
--   (limit 5 000 000 zł); 0 oznacza odliczenie do 50% straty (pkt 1 albo
--   pozostałe lata po pkt 2).
--
-- Kwoty jako TEKST (`Decimal` w Pythonie, bez binarnych artefaktów REAL), tak
-- jak w `informacja_pit` i `wplata`. Limity (50%, 5 000 000 zł, 5 lat) nie są
-- w tabeli: żyją w `podatki.rejestr_regul`, bo zależą od daty.

BEGIN;

CREATE TABLE IF NOT EXISTS strata_z_lat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Rok podatkowy, w którym powstała strata (nie rok odliczenia).
    rok_powstania INTEGER NOT NULL CHECK (rok_powstania >= 2000),
    kwota TEXT NOT NULL
        CHECK (kwota GLOB '[0-9]*.[0-9][0-9]' AND kwota NOT GLOB '*[^0-9.]*' AND kwota NOT GLOB '*.*.*'),
    pochodzenie TEXT NOT NULL CHECK (pochodzenie IN ('reczne', 'ksiegi')),
    odliczono_przed_programem TEXT NOT NULL DEFAULT '0.00'
        CHECK (odliczono_przed_programem GLOB '[0-9]*.[0-9][0-9]'
               AND odliczono_przed_programem NOT GLOB '*[^0-9.]*'
               AND odliczono_przed_programem NOT GLOB '*.*.*'),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok_powstania)
);

CREATE INDEX IF NOT EXISTS idx_strata_z_lat_entity
    ON strata_z_lat (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_strata_z_lat_entity_id
AFTER INSERT ON strata_z_lat
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE strata_z_lat
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS strata_odliczenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strata_id INTEGER NOT NULL REFERENCES strata_z_lat (id),
    -- Rok podatkowy, w którym kwota pomniejsza dochód (rok odliczenia).
    rok INTEGER NOT NULL CHECK (rok >= 2000),
    kwota TEXT NOT NULL
        CHECK (kwota GLOB '[0-9]*.[0-9][0-9]' AND kwota NOT GLOB '*[^0-9.]*' AND kwota NOT GLOB '*.*.*'),
    jednorazowe INTEGER NOT NULL DEFAULT 0 CHECK (jednorazowe IN (0, 1)),
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (strata_id, rok)
);

CREATE INDEX IF NOT EXISTS idx_strata_odliczenie_rok
    ON strata_odliczenie (rok);

CREATE INDEX IF NOT EXISTS idx_strata_odliczenie_entity
    ON strata_odliczenie (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_strata_odliczenie_entity_id
AFTER INSERT ON strata_odliczenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE strata_odliczenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
