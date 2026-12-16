-- Znacznik podmiotu na wierszu przekształcenia, tak jak na każdej tabeli biznesowej.
--
-- Tabela ma jeden wiersz na bazę, ale wiersz nadal jest danymi konkretnego podmiotu:
-- bez znacznika nie da się go odróżnić po scaleniu baz ani odmówić zapisu do cudzej bazy
-- (zasada z 0016). Kolumnę dostaje wartość przez wyzwalacz, tak jak w pozostałych tabelach.

ALTER TABLE przeksztalcenie ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

UPDATE przeksztalcenie
   SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = ''
   AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER trg_przeksztalcenie_entity_id
AFTER INSERT ON przeksztalcenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE przeksztalcenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
