-- Migracja 0402: znacznik podmiotu (`entity_id`) dla tabel biznesowych, które go nie miały.
--
-- POWÓD. Reguła z migracji 0211 i test `tests/test_core_podmiot.py`: każda tabela biznesowa niesie
-- `entity_id`, bo po scaleniu baz wiersz bez znacznika nie da się przypisać do podmiotu. Trzy tabele
-- powstały bez niego: `jpk_nadwyzka_otwarcia` (0321), `ubezpieczony_status_historia` (0302) i
-- `oswiadczenie_chorobowe_roku` (0339).
--
-- Wyzwalacz jest jak w 0236 i 0372: uzupełnia znacznik tylko wtedy, gdy kod go nie podał i gdy
-- baza ma właściciela. Wiersze sprzed tej migracji dostają właściciela tą samą regułą.

BEGIN;

ALTER TABLE jpk_nadwyzka_otwarcia ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';
ALTER TABLE ubezpieczony_status_historia ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';
ALTER TABLE oswiadczenie_chorobowe_roku ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

UPDATE jpk_nadwyzka_otwarcia SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE ubezpieczony_status_historia SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE oswiadczenie_chorobowe_roku SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_jpk_nadwyzka_otwarcia_entity_id
AFTER INSERT ON jpk_nadwyzka_otwarcia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_nadwyzka_otwarcia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_ubezpieczony_status_historia_entity_id
AFTER INSERT ON ubezpieczony_status_historia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ubezpieczony_status_historia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_oswiadczenie_chorobowe_roku_entity_id
AFTER INSERT ON oswiadczenie_chorobowe_roku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE oswiadczenie_chorobowe_roku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
