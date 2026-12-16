-- Dane środka trwałego potrzebne do korekty z art. 91 ust. 2 i 7a ustawy o VAT: rok oddania do
-- użytkowania (od niego liczy się 5 albo 10 lat okresu korekty) i to, czy środek jest
-- nieruchomością albo prawem wieczystego użytkowania gruntu (wtedy 10 lat, nie 5).
--
-- Program ich nie zgaduje. Gdy środek jest już w ewidencji (`srodek_trwaly` z tą fakturą), rok
-- bierze się z `data_przyjecia` i kolumna `rok_oddania` zostaje NULL, żeby nie dublować danych.
-- Rodzaju (nieruchomość czy nie) ewidencja nie niesie, więc człowiek podaje go zawsze.
CREATE TABLE IF NOT EXISTS rejestr_vat_srodek_korekty (
    faktura_zakupu_id INTEGER PRIMARY KEY REFERENCES faktura_zakupu (id),
    rok_oddania INTEGER CHECK (rok_oddania IS NULL OR rok_oddania BETWEEN 1900 AND 2100),
    nieruchomosc INTEGER NOT NULL CHECK (nieruchomosc IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_srodek_korekty_entity_id
AFTER INSERT ON rejestr_vat_srodek_korekty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_srodek_korekty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
