-- Migracja 0168: dowód wywozu dla dostawy ze stawką 0 % (WDT i eksport towarów).
--
-- Stawkę 0 % wolno zastosować, gdy podatnik przed upływem terminu do złożenia deklaracji
-- za dany okres ma dowody wywozu (art. 42 ust. 1 pkt 2 i art. 41 ust. 6 ustawy o VAT).
-- `data_otrzymania` to dzień, w którym dowód trafił do programu; program porównuje go
-- z terminem deklaracji przy generowaniu JPK_V7M/V7K.

BEGIN;

CREATE TABLE dowod_wdt_eksportu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_sprzedazy_id INTEGER NOT NULL UNIQUE REFERENCES faktura_sprzedazy (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('WDT', 'EKS')),
    data_otrzymania TEXT NOT NULL,                -- 'RRRR-MM-DD'
    dokument TEXT NOT NULL,                       -- np. numer CMR, MRN, potwierdzenie przewoźnika
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_dowod_wdt_eksportu_entity_id
AFTER INSERT ON dowod_wdt_eksportu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dowod_wdt_eksportu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
