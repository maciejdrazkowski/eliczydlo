-- Zakład spółki poza gminą siedziby do informacji CIT-ST, art. 28 ust. 1 ustawy o CIT. Czynny jest jeden zakład na rok i gminę.
-- Cofnięcie to osobny wiersz z `cofa_id`, a cofnięty zostaje. Liczbę zatrudnionych trzymamy w sztukach.
CREATE TABLE cit_zaklad (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  gmina TEXT NOT NULL CHECK (trim(gmina) <> ''),
  powiat TEXT NOT NULL CHECK (trim(powiat) <> ''),
  wojewodztwo TEXT NOT NULL CHECK (trim(wojewodztwo) <> ''),
  zatrudnieni INTEGER NOT NULL CHECK (zatrudnieni >= 0),
  cofa_id INTEGER UNIQUE REFERENCES cit_zaklad (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_zaklad_zmiana BEFORE UPDATE ON cit_zaklad
WHEN NEW.id IS NOT OLD.id OR NEW.rok IS NOT OLD.rok OR NEW.gmina IS NOT OLD.gmina OR NEW.powiat IS NOT OLD.powiat OR NEW.wojewodztwo IS NOT OLD.wojewodztwo OR NEW.zatrudnieni IS NOT OLD.zatrudnieni OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_zaklad_usun BEFORE DELETE ON cit_zaklad
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_zaklad_podmiana_wstaw BEFORE INSERT ON cit_zaklad
WHEN EXISTS (SELECT 1 FROM cit_zaklad p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_zaklad_podmiana_zmiana BEFORE UPDATE ON cit_zaklad
WHEN EXISTS (SELECT 1 FROM cit_zaklad p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_zaklad_cofa BEFORE INSERT ON cit_zaklad
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_zaklad o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_cit_zaklad_czynny BEFORE INSERT ON cit_zaklad
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_zaklad s WHERE s.rok IS NEW.rok AND s.gmina IS NEW.gmina AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_zaklad c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
