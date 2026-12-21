-- Migracja 0290: powrót towaru z magazynu call-off jako pozycja grupy 4 z P_Cd = 2 w informacji
-- VAT-UE (art. 100 ust. 1 pkt 5 i ust. 3 pkt 2 ustawy o VAT; schema VAT-UE(5) v2-0E, Grupa4/P_Cd).
--
-- CHECK w `vat_ue_informacja_pozycja` (0078, 0167, 0243) przyjmuje dla grupy CO tylko flagę 1,
-- czyli wysyłkę do magazynu. Powrót zapisuje tę samą grupę z flagą 2, więc tabela idzie przez
-- kopię jak w 0243. Wiersze i klucze zostają bez zmian, a trigger entity_id odtwarzamy.

BEGIN;

ALTER TABLE vat_ue_informacja_pozycja RENAME TO vat_ue_informacja_pozycja_przed_0290;

CREATE TABLE vat_ue_informacja_pozycja (
    informacja_id INTEGER NOT NULL REFERENCES vat_ue_informacja (id),
    grupa TEXT NOT NULL CHECK (grupa IN ('WDT', 'WNT', 'USL', 'CO')),
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),
    nr_vat TEXT NOT NULL CHECK (length(nr_vat) BETWEEN 1 AND 12),
    flaga INTEGER NOT NULL CHECK (flaga IN (0, 1, 2)),
    kwota INTEGER NOT NULL CHECK (kwota >= 0),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((grupa = 'WDT' AND flaga IN (1, 2)) OR (grupa = 'WNT' AND flaga = 1)
        OR (grupa = 'USL' AND flaga = 0) OR (grupa = 'CO' AND flaga IN (1, 2))),
    PRIMARY KEY (informacja_id, grupa, kraj, nr_vat, flaga)
);

INSERT INTO vat_ue_informacja_pozycja
    SELECT informacja_id, grupa, kraj, nr_vat, flaga, kwota, entity_id
      FROM vat_ue_informacja_pozycja_przed_0290;

DROP TABLE vat_ue_informacja_pozycja_przed_0290;

CREATE TRIGGER trg_vat_ue_informacja_pozycja_entity_id
AFTER INSERT ON vat_ue_informacja_pozycja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_ue_informacja_pozycja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
