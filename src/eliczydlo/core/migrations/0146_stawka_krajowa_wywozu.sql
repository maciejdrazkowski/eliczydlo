-- Migracja 0146: stawka krajowa dla dostawy, którą wykazuje się ze stawką krajową
-- zamiast 0 % (WDT albo eksport bez dowodu wywozu w terminie).
--
-- Art. 42 ust. 12 pkt 1 i 2 ustawy o VAT oraz art. 41 ust. 7a: dostawę wykazuje się
-- w okresie późniejszym „ze stawką właściwą dla dostawy danego towaru na terytorium
-- kraju". Tej stawki program nie ma na pozycji faktury (wystawionej ze stawką 0 %),
-- więc wpisuje ją człowiek. Bez wpisu program nie zgaduje: ta pozycja nie wchodzi do
-- JPK tego okresu, a skrzynka pokazuje, co wpisać.

BEGIN;

CREATE TABLE stawka_krajowa_wywozu (
    faktura_sprzedazy_id INTEGER NOT NULL UNIQUE REFERENCES faktura_sprzedazy (id),
    stawka_vat TEXT NOT NULL CHECK (stawka_vat IN ('23', '8', '5')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_stawka_krajowa_wywozu_entity_id
AFTER INSERT ON stawka_krajowa_wywozu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE stawka_krajowa_wywozu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
