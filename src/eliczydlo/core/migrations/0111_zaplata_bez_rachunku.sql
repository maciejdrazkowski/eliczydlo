-- Migracja 0111: zapłaty faktury zakupu bez rachunku płatniczego (gotówka).
--
-- Płatność dotycząca transakcji powyżej 15 000 zł, dokonana bez pośrednictwa
-- rachunku płatniczego, wyklucza koszt w tej części (art. 22p ust. 1 pkt 1
-- PIT w brzmieniu do 31.12.2026, art. 22p ust. 1 PIT od 1.01.2027). Taka
-- zapłata nie przechodzi przez wyciąg, więc bez osobnego zapisu program nie
-- widziałby jej i liczyłby fakturę jako nieopłaconą.
--
-- Zapis jest dowodem zapłaty, nie opisem przelewu. Kwota dodatnia.

CREATE TABLE IF NOT EXISTS zaplata_bez_rachunku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    data TEXT NOT NULL,                     -- 'YYYY-MM-DD', dzień zapłaty
    kwota TEXT NOT NULL,                    -- Decimal jako TEXT, dodatnia
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_zaplata_bez_rachunku_faktura
    ON zaplata_bez_rachunku (faktura_zakupu_id);

-- Znacznik podmiotu jak w migracji 0016 i 0018.
CREATE TRIGGER IF NOT EXISTS trg_zaplata_bez_rachunku_entity_id
AFTER INSERT ON zaplata_bez_rachunku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zaplata_bez_rachunku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
