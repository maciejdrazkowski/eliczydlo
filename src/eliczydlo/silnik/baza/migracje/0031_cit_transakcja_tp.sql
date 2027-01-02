-- Transakcje do dokumentacji cen transferowych w roku podatkowym. Cofnięcie to osobny wiersz z `cofa_id`, a wpis zostaje.
CREATE TABLE transakcja_tp (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok_od TEXT NOT NULL CHECK (date(rok_od) IS rok_od),
  rok_do TEXT NOT NULL CHECK (date(rok_do) IS rok_do),
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('towarowa','finansowa','uslugowa','inna')),
  strona TEXT NOT NULL CHECK (strona IN ('kosztowa','przychodowa')),
  wartosc_gr INTEGER NOT NULL CHECK (wartosc_gr > 0),
  powiazany INTEGER NOT NULL CHECK (powiazany IN (0,1)),
  raj INTEGER CHECK (raj IS NULL OR raj IN (0,1)),  -- NULL = nie wiadomo, czy kontrahent jest z kraju stosującego szkodliwą konkurencję
  zwolnienie INTEGER NOT NULL CHECK (zwolnienie IN (0,1)),
  podstawa_zwolnienia TEXT,                         -- NULL = bez zwolnienia
  cofa_id INTEGER UNIQUE REFERENCES transakcja_tp (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_transakcja_tp_zmiana BEFORE UPDATE ON transakcja_tp
WHEN NEW.id IS NOT OLD.id OR NEW.rok_od IS NOT OLD.rok_od OR NEW.rok_do IS NOT OLD.rok_do OR NEW.nazwa IS NOT OLD.nazwa OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.strona IS NOT OLD.strona OR NEW.wartosc_gr IS NOT OLD.wartosc_gr OR NEW.powiazany IS NOT OLD.powiazany OR NEW.raj IS NOT OLD.raj OR NEW.zwolnienie IS NOT OLD.zwolnienie OR NEW.podstawa_zwolnienia IS NOT OLD.podstawa_zwolnienia OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_transakcja_tp_usun BEFORE DELETE ON transakcja_tp
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_transakcja_tp_podmiana_wstaw BEFORE INSERT ON transakcja_tp
WHEN EXISTS (SELECT 1 FROM transakcja_tp p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_transakcja_tp_podmiana_zmiana BEFORE UPDATE ON transakcja_tp
WHEN EXISTS (SELECT 1 FROM transakcja_tp p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_transakcja_tp_cofa BEFORE INSERT ON transakcja_tp
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM transakcja_tp o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
