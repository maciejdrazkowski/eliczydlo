-- Migracja 0424: dowód wywozu i stawka krajowa dla WDT z przemieszczenia własnych towarów.
--
-- Przemieszczenie WDT z art. 13 ust. 3 to dostawa WDT, więc art. 42 ust. 14 ustawy o VAT odsyła do
-- ust. 1–4, 11 i 12 tak samo jak do faktury: 0 % wymaga dowodu wywozu przed terminem deklaracji,
-- a bez niego dostawę wykazuje się ze stawką krajową w okresie z ust. 12. Dowód i stawka są więc
-- zapisywane przy przemieszczeniu, a nie w fakturze, która nie istnieje.
--
-- `zapisany_przed_0424` oznacza przemieszczenia wpisane przed tą migracją. Nie mają dowodu, a program
-- nie zmienia ich stawki bez decyzji człowieka: dopóki nie wpisze się dowodu ani stawki, JPK wykazuje je
-- tak jak przed migracją, a skrzynka pokazuje pozycję do uzupełnienia.

BEGIN;

CREATE TABLE dowod_wywozu_przemieszczenia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    przemieszczenie_id INTEGER NOT NULL UNIQUE REFERENCES rejestr_vat_przemieszczenie (id),
    data_otrzymania TEXT NOT NULL,                -- 'RRRR-MM-DD'
    dokument TEXT NOT NULL CHECK (length(trim(dokument)) > 0),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_dowod_wywozu_przemieszczenia_entity_id
AFTER INSERT ON dowod_wywozu_przemieszczenia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dowod_wywozu_przemieszczenia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN stawka_krajowa TEXT
    CHECK (stawka_krajowa IS NULL OR stawka_krajowa IN ('23', '8', '5'));

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN zapisany_przed_0424 INTEGER NOT NULL DEFAULT 0
    CHECK (zapisany_przed_0424 IN (0, 1));

UPDATE rejestr_vat_przemieszczenie SET zapisany_przed_0424 = 1;

COMMIT;
