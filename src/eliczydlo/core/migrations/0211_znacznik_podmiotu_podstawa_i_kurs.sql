-- Znacznik podmiotu na dwóch tabelach biznesowych, które dotąd go nie miały: podstawie
-- zaliczek uproszczonych i kursie waluty dekretu. Każdy wiersz niesie `entity_id`, żeby
-- nie dało się go przypisać do cudzego podmiotu po scaleniu baz (zasada z 0016).
-- Kolumnę wypełnia wyzwalacz, tak jak w pozostałych tabelach.

ALTER TABLE zaliczka_uproszczona_podstawa ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

UPDATE zaliczka_uproszczona_podstawa
   SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = ''
   AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_zaliczka_uproszczona_podstawa_entity_id
AFTER INSERT ON zaliczka_uproszczona_podstawa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zaliczka_uproszczona_podstawa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Kurs dekretu nie zmienia się po zapisie (trigger z 0178). Wyzwalacz stempla znacznik
-- UPDATE-em, więc stary trigger odmówiłby także jego. Wyjątek jest wąski: dopuszczalna
-- jest wyłącznie zmiana pustego `entity_id` na podmiot, z nietkniętymi wszystkimi
-- pozostałymi kolumnami. Każda inna zmiana nadal przerywa zapis.
ALTER TABLE dekret_kurs_waluty ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

DROP TRIGGER IF EXISTS trg_dekret_kurs_waluty_niezmienny_update;

CREATE TRIGGER trg_dekret_kurs_waluty_niezmienny_update
BEFORE UPDATE ON dekret_kurs_waluty
WHEN NOT (
    OLD.entity_id = ''
    AND NEW.entity_id <> ''
    AND NEW.dekret_id IS OLD.dekret_id
    AND NEW.waluta IS OLD.waluta
    AND NEW.kurs IS OLD.kurs
    AND NEW.tabela_nbp IS OLD.tabela_nbp
    AND NEW.data_kursu IS OLD.data_kursu
    AND NEW.zrodlo IS OLD.zrodlo
    AND NEW.netto_waluty IS OLD.netto_waluty
    AND NEW.vat_waluty IS OLD.vat_waluty
)
BEGIN
    SELECT RAISE(ABORT, 'Kurs waluty dekretu jest częścią dowodu i nie zmienia się po zapisie.');
END;

UPDATE dekret_kurs_waluty
   SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = ''
   AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_dekret_kurs_waluty_entity_id
AFTER INSERT ON dekret_kurs_waluty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dekret_kurs_waluty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE dekret_id = NEW.dekret_id;
END;
