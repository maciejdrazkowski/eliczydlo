-- Reszty ulg z kwot rocznika i ich odliczenia. Kwota przypada osobie (NULL = właściciel JDG).
-- Cofnięcie to osobny wiersz z `cofa_id`, a wiersz cofany zostaje.
CREATE TABLE ulga_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ulga TEXT NOT NULL CHECK (ulga IN ('br','prototyp','zwiekszenie_przychodow','termomodernizacja','zabytki','terminal','wot','robotyzacja','asi')),
  rok_powstania INTEGER NOT NULL, rok_liczenia INTEGER NOT NULL,
  osoba_id INTEGER REFERENCES osoba (id),   -- NULL = właściciel JDG
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr >= 0),
  dodatkowa_gr INTEGER NOT NULL CHECK (dodatkowa_gr BETWEEN 0 AND kwota_gr),   -- z art. 26e ust. 3d
  cofa_id INTEGER UNIQUE REFERENCES ulga_kwota (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (ulga = 'termomodernizacja' OR rok_liczenia >= rok_powstania),   -- tam lata biegną od pierwszego wydatku
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TABLE ulga_odliczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ulga_kwota_id INTEGER NOT NULL REFERENCES ulga_kwota (id),
  rok INTEGER NOT NULL, miesiac TEXT CHECK (miesiac IS NULL OR date(miesiac || '-01') IS miesiac || '-01'),
  sposob TEXT NOT NULL CHECK (sposob IN ('odliczenie','zwrot','pomniejszenie_zaliczek')),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),  -- zużyta część ulgi, nie podatek
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),   -- NULL tylko przy odliczeniu od podstawy
  cofa_id INTEGER UNIQUE REFERENCES ulga_odliczenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((sposob = 'pomniejszenie_zaliczek') = (miesiac IS NOT NULL)),
  CHECK ((sposob = 'odliczenie') = (obliczenie_id IS NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- wyzwalacze ulga_kwota
CREATE TRIGGER trg_ulga_kwota_zmiana BEFORE UPDATE ON ulga_kwota
WHEN NEW.id IS NOT OLD.id OR NEW.ulga IS NOT OLD.ulga OR NEW.rok_powstania IS NOT OLD.rok_powstania OR NEW.rok_liczenia IS NOT OLD.rok_liczenia OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.dodatkowa_gr IS NOT OLD.dodatkowa_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_kwota_usun BEFORE DELETE ON ulga_kwota
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ulga_kwota_podmiana_wstaw BEFORE INSERT ON ulga_kwota
WHEN EXISTS (SELECT 1 FROM ulga_kwota p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_kwota_podmiana_zmiana BEFORE UPDATE ON ulga_kwota
WHEN EXISTS (SELECT 1 FROM ulga_kwota p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_kwota_cofa BEFORE INSERT ON ulga_kwota
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM ulga_kwota o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_ulga_kwota_czynny BEFORE INSERT ON ulga_kwota
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM ulga_kwota s WHERE s.ulga IS NEW.ulga AND s.rok_powstania IS NEW.rok_powstania AND s.rok_liczenia IS NEW.rok_liczenia AND s.osoba_id IS NEW.osoba_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM ulga_kwota c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- wyzwalacze ulga_odliczenie
CREATE TRIGGER trg_ulga_odliczenie_zmiana BEFORE UPDATE ON ulga_odliczenie
WHEN NEW.id IS NOT OLD.id OR NEW.ulga_kwota_id IS NOT OLD.ulga_kwota_id OR NEW.rok IS NOT OLD.rok OR NEW.miesiac IS NOT OLD.miesiac OR NEW.sposob IS NOT OLD.sposob OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_odliczenie_usun BEFORE DELETE ON ulga_odliczenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ulga_odliczenie_podmiana_wstaw BEFORE INSERT ON ulga_odliczenie
WHEN EXISTS (SELECT 1 FROM ulga_odliczenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_odliczenie_podmiana_zmiana BEFORE UPDATE ON ulga_odliczenie
WHEN EXISTS (SELECT 1 FROM ulga_odliczenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_odliczenie_cofa BEFORE INSERT ON ulga_odliczenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM ulga_odliczenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_ulga_odliczenie_czynny BEFORE INSERT ON ulga_odliczenie
WHEN NEW.cofa_id IS NULL AND NEW.miesiac IS NOT NULL AND EXISTS (
    SELECT 1 FROM ulga_odliczenie s WHERE s.ulga_kwota_id IS NEW.ulga_kwota_id AND s.rok IS NEW.rok AND s.miesiac IS NEW.miesiac AND s.sposob IS NEW.sposob AND s.miesiac IS NOT NULL AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM ulga_odliczenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

