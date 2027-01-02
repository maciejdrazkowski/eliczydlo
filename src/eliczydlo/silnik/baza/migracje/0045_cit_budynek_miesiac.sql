-- Budynki podatku od przychodów z budynków za miesiąc, art. 24b ustawy o CIT. Cofnięcie to osobny wiersz z `cofa_id`,
-- a wiersz cofany zostaje. Jeden czynny budynek na miesiąc i nazwę, bez UNIQUE, bo cofnięty wiersz zostaje w tabeli.
CREATE TABLE cit_budynek_miesiac (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  od TEXT NOT NULL CHECK (date(od) IS od AND substr(od, 9, 2) = '01'),
  "do" TEXT NOT NULL CHECK (date("do") IS "do"),
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  wartosc_poczatkowa_gr INTEGER NOT NULL CHECK (wartosc_poczatkowa_gr >= 0),
  powierzchnia_setne INTEGER NOT NULL CHECK (powierzchnia_setne > 0),
  powierzchnia_oddana_setne INTEGER NOT NULL CHECK (powierzchnia_oddana_setne >= 0),
  powierzchnia_spoleczna_setne INTEGER NOT NULL CHECK (powierzchnia_spoleczna_setne >= 0),
  zwolniony_program INTEGER NOT NULL CHECK (zwolniony_program IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES cit_budynek_miesiac (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_budynek_miesiac_zmiana BEFORE UPDATE ON cit_budynek_miesiac
WHEN NEW.id IS NOT OLD.id OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.nazwa IS NOT OLD.nazwa OR NEW.wartosc_poczatkowa_gr IS NOT OLD.wartosc_poczatkowa_gr OR NEW.powierzchnia_setne IS NOT OLD.powierzchnia_setne OR NEW.powierzchnia_oddana_setne IS NOT OLD.powierzchnia_oddana_setne OR NEW.powierzchnia_spoleczna_setne IS NOT OLD.powierzchnia_spoleczna_setne OR NEW.zwolniony_program IS NOT OLD.zwolniony_program OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_budynek_miesiac_usun BEFORE DELETE ON cit_budynek_miesiac
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_budynek_miesiac_podmiana_wstaw BEFORE INSERT ON cit_budynek_miesiac
WHEN EXISTS (SELECT 1 FROM cit_budynek_miesiac p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_budynek_miesiac_podmiana_zmiana BEFORE UPDATE ON cit_budynek_miesiac
WHEN EXISTS (SELECT 1 FROM cit_budynek_miesiac p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_budynek_miesiac_cofa BEFORE INSERT ON cit_budynek_miesiac
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_budynek_miesiac o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_cit_budynek_miesiac_czynny BEFORE INSERT ON cit_budynek_miesiac
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_budynek_miesiac s WHERE s.od IS NEW.od AND s.nazwa IS NEW.nazwa AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_budynek_miesiac c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
