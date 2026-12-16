-- Zarząd jednoosobowy albo wieloosobowy (art. 52 ust. 2b ustawy o rachunkowości).
-- NULL w `zarzad_jednoosobowy` znaczy „nie wpisano": program tego nie zgaduje.
-- Przy zarządzie wieloosobowym każdy pozostały członek ma wpis: oświadczenie
-- o spełnieniu wymagań albo odmowę, i tylko te dwie wartości są dozwolone.

BEGIN;

ALTER TABLE sprawozdanie_podpis ADD COLUMN zarzad_jednoosobowy INTEGER
    CHECK (zarzad_jednoosobowy IS NULL OR zarzad_jednoosobowy IN (0, 1));

CREATE TABLE sprawozdanie_czlonek_zarzadu (
    okres_id INTEGER NOT NULL REFERENCES okres_obrotowy(id),
    nazwisko TEXT NOT NULL CHECK (trim(nazwisko) <> ''),
    oswiadczenie TEXT NOT NULL CHECK (oswiadczenie IN ('oswiadczenie', 'odmowa')),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    PRIMARY KEY (okres_id, nazwisko)
);

COMMIT;
