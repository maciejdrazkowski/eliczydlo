-- Znacznik podmiotu na `umowa_zwolnienie_art21` (0105) i `iwa_ciaglosc_zgloszenia` (0155).
-- Obie tabele powstały bez `entity_id`, a każda tabela biznesowa ma go nieść (test
-- `test_kazda_tabela_biznesowa_ma_znacznik_podmiotu`). Ta sama naprawa co w 0028: kolumna,
-- backfill dla wierszy, które już istnieją, i wyzwalacz dla nowych.
--
-- Backfill ustawia znacznik tylko wtedy, gdy podmiot jest już zapisany; na świeżej bazie
-- tabela `podmiot` jest w tym momencie pusta, więc nic się nie zmienia.

ALTER TABLE umowa_zwolnienie_art21 ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

UPDATE umowa_zwolnienie_art21
   SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = ''
   AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_umowa_zwolnienie_art21_entity_id
AFTER INSERT ON umowa_zwolnienie_art21
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE umowa_zwolnienie_art21
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

ALTER TABLE iwa_ciaglosc_zgloszenia ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

UPDATE iwa_ciaglosc_zgloszenia
   SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = ''
   AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_iwa_ciaglosc_zgloszenia_entity_id
AFTER INSERT ON iwa_ciaglosc_zgloszenia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE iwa_ciaglosc_zgloszenia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
