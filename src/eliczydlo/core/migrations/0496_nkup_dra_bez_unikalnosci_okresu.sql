-- Migracja 0496: nkup składek płatnika bez unikalności okresu DRA.
--
-- Jedna DRA może mieć listy z dwóch miesięcy należności, więc nkup składek idzie osobną różnicą na każdy miesiąc.
-- Stare UNIQUE na `dra_okres` tego nie dopuszczało. Jedyność „jeden automatyczny komplet na DRA” pilnuje
-- `_sprawdz_warunki_nkup_dra` w usłudze, nie indeks. Tabela jest przebudowywana, bo SQLite nie zdejmuje UNIQUE.
-- `odwrocenie_nkup` wskazuje `nkup_dra`, więc klucze obce są wyłączone na czas przebudowy (jak w innych przebudowach).
-- Wyzwalacze z 0087 są odtwarzane po zmianie nazwy tabeli; wiersze, klucze `roznica_id` i `entity_id` zostają.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE nkup_dra_nowy (
    roznica_id INTEGER PRIMARY KEY REFERENCES roznica_podatkowa (id) ON DELETE CASCADE,

    dra_okres TEXT NOT NULL
        CHECK (dra_okres GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),

    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO nkup_dra_nowy (roznica_id, dra_okres, entity_id)
SELECT roznica_id, dra_okres, entity_id
  FROM nkup_dra;

DROP TABLE nkup_dra;

ALTER TABLE nkup_dra_nowy RENAME TO nkup_dra;

CREATE INDEX idx_nkup_dra_okres ON nkup_dra (dra_okres);

CREATE TRIGGER trg_nkup_dra_rodzaj_insert
BEFORE INSERT ON nkup_dra
WHEN (SELECT rodzaj FROM roznica_podatkowa WHERE id = NEW.roznica_id) IS NOT 'nkup'
BEGIN
    SELECT RAISE(ABORT, 'Z DRA wiąże się wyłącznie korektę rodzaju nkup.');
END;

-- Ten sam wzorzec co każda tabela biznesowa (migracja 0016): wartość znacznika podmiotu
-- jest różna w każdej instalacji, więc wypełnia ją wyzwalacz, a nie DEFAULT.
CREATE TRIGGER trg_nkup_dra_entity_id
AFTER INSERT ON nkup_dra
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nkup_dra
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
