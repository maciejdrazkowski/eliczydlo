-- Dane środka trwałego z WNT albo importu towarów do korekty z proporcji (art. 91 ust. 2 i 7a ustawy o VAT).
--
-- Odpowiednik `rejestr_vat_srodek_korekty` (0204) dla nabycia: wiersz nabycia nie ma faktury zakupu, więc klucz to
-- `nabycie_id` z `rejestr_vat_nabycie_towarow`. Dane zapisuje ta sama usługa co dla zakupu (okno, strona, CLI).
-- Ewidencja środka (`srodek_trwaly`) nie wiąże nabycia z datą przyjęcia, więc rok i miesiąc oddania wpisuje człowiek.
-- Program ich nie zgaduje: brak danych to odmowa albo pozycja do wyjaśnień, nie wartość domyślna.
CREATE TABLE IF NOT EXISTS rejestr_vat_srodek_nabycia (
    nabycie_id INTEGER PRIMARY KEY REFERENCES rejestr_vat_nabycie_towarow (id),
    rok_oddania INTEGER NOT NULL CHECK (rok_oddania BETWEEN 2004 AND 2100),
    miesiac_oddania INTEGER CHECK (miesiac_oddania IS NULL OR miesiac_oddania BETWEEN 1 AND 12),
    nieruchomosc INTEGER CHECK (nieruchomosc IS NULL OR nieruchomosc IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_srodek_nabycia_entity_id
AFTER INSERT ON rejestr_vat_srodek_nabycia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_srodek_nabycia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
