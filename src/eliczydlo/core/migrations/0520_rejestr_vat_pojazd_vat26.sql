BEGIN;

-- Data złożenia informacji VAT-26 o pojeździe (art. 86a ust. 12 i 13 ustawy o VAT). Termin ma pojazd, a nie
-- faktura, więc wiersz jest po numerze pojazdu (tak jak `rejestr_vat_pojazd.numer_pojazdu`). Złożenie po zmianie
-- przeznaczenia zostaje w `rejestr_vat_zmiana_przeznaczenia.data_zlozenia_vat26` (migracja 0435).
CREATE TABLE rejestr_vat_pojazd_vat26 (
    numer_pojazdu TEXT PRIMARY KEY,
    data_zlozenia TEXT NOT NULL CHECK (date(data_zlozenia) IS data_zlozenia),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Ten sam wzorzec znacznika podmiotu co `trg_rejestr_vat_import_uslug_entity_id` z migracji 0050.
CREATE TRIGGER trg_rejestr_vat_pojazd_vat26_entity_id
AFTER INSERT ON rejestr_vat_pojazd_vat26
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_pojazd_vat26
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
