-- Migracja 0418: znacznik podmiotu (`entity_id`) dla `okres_wspolnika_chorobowa`.
--
-- POWÓD. Reguła z migracji 0211 i test `tests/test_core_podmiot.py`: każda tabela biznesowa niesie
-- `entity_id`, bo po scaleniu baz wiersz bez znacznika nie da się przypisać do podmiotu. Tabela
-- zmian odpowiedzi o chorobową wspólnika powstała bez niego (migracja 0406), a ta sama reguła
-- obowiązuje od 0402. Migracji 0406 nie zmieniamy, bo mogła już zostać zastosowana w bazach.
--
-- Wyzwalacz jest jak w 0402: uzupełnia znacznik tylko wtedy, gdy kod go nie podał i gdy
-- baza ma właściciela. Wiersze sprzed tej migracji dostają właściciela tą samą regułą.

BEGIN;

ALTER TABLE okres_wspolnika_chorobowa ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

UPDATE okres_wspolnika_chorobowa SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_okres_wspolnika_chorobowa_entity_id
AFTER INSERT ON okres_wspolnika_chorobowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE okres_wspolnika_chorobowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
