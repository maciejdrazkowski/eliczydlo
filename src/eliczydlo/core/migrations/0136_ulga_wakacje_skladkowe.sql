-- Migracja 0136: rodzaj ulgi „wakacje_skladkowe” (art. 17a ustawy o systemie
-- ubezpieczeń społecznych). Zwolnienie z opłacenia składek emerytalnych,
-- rentowych i wypadkowej za wskazany miesiąc kalendarzowy; składki za ten
-- miesiąc finansuje budżet (art. 16 ust. 4a). SQLite nie zmienia CHECK-u na
-- istniejącej kolumnie, więc tabela przechodzi przebudowę jak w 0084.
-- Wiersze sprzed migracji zachowują id, daty i podstawę prawną.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE ulga_skladkowa_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres_ubezpieczenia_id INTEGER NOT NULL
        REFERENCES okres_ubezpieczenia (id),

    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'ulga_na_start', 'preferencyjne_skladki', 'maly_zus_plus', 'wakacje_skladkowe'
    )),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    podstawa_prawna TEXT NOT NULL CHECK (trim(podstawa_prawna) <> ''),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO ulga_skladkowa_nowa (
    id, okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do,
    podstawa_prawna, utworzono_ts, entity_id
)
SELECT
    id, okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do,
    podstawa_prawna, utworzono_ts, entity_id
FROM ulga_skladkowa;

DROP TABLE ulga_skladkowa;
ALTER TABLE ulga_skladkowa_nowa RENAME TO ulga_skladkowa;

CREATE INDEX idx_ulga_skladkowa_okres
    ON ulga_skladkowa (okres_ubezpieczenia_id, obowiazuje_od);

CREATE UNIQUE INDEX uq_ulga_skladkowa_rodzaj_od
    ON ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, obowiazuje_od);

CREATE TRIGGER trg_ulga_skladkowa_entity_id
AFTER INSERT ON ulga_skladkowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ulga_skladkowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
