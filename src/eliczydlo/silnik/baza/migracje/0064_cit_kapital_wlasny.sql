-- Koszt dopłat i zatrzymanego zysku CIT: wkłady, ujęcia roku i zwroty. Cofnięcie to osobny wiersz z `cofa_id`, a wpis zostaje.
-- Wkład wpisany raz nie zmienia się. Rodzaj to dopłata albo zysk zatrzymany.
CREATE TABLE cit_wklad_kapitalu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('doplata','zysk_zatrzymany')),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  data_wplywu TEXT NOT NULL CHECK (date(data_wplywu) IS data_wplywu),
  na_pokrycie_straty INTEGER NOT NULL CHECK (na_pokrycie_straty IN (0,1)),
  bez_uzasadnienia INTEGER NOT NULL CHECK (bez_uzasadnienia IN (0,1)),
  dekret_id INTEGER,
  cofa_id INTEGER UNIQUE REFERENCES cit_wklad_kapitalu (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_wklad_kapitalu_zmiana BEFORE UPDATE ON cit_wklad_kapitalu
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.data_wplywu IS NOT OLD.data_wplywu OR NEW.na_pokrycie_straty IS NOT OLD.na_pokrycie_straty OR NEW.bez_uzasadnienia IS NOT OLD.bez_uzasadnienia OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_wklad_kapitalu_usun BEFORE DELETE ON cit_wklad_kapitalu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_wklad_kapitalu_podmiana_wstaw BEFORE INSERT ON cit_wklad_kapitalu
WHEN EXISTS (SELECT 1 FROM cit_wklad_kapitalu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_wklad_kapitalu_podmiana_zmiana BEFORE UPDATE ON cit_wklad_kapitalu
WHEN EXISTS (SELECT 1 FROM cit_wklad_kapitalu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_wklad_kapitalu_cofa BEFORE INSERT ON cit_wklad_kapitalu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_wklad_kapitalu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Ujęcie kosztu roku: numer różnicy spoza ksiąg, która go niesie. Jeden czynny wiersz na rok, bo ponowne ujęcie
-- najpierw cofa poprzedni.
CREATE TABLE cit_koszt_kapitalu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok TEXT NOT NULL CHECK (date(rok) IS rok),
  roznica_id INTEGER NOT NULL REFERENCES roznica_podatkowa (id),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  cofa_id INTEGER UNIQUE REFERENCES cit_koszt_kapitalu (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_koszt_kapitalu_zmiana BEFORE UPDATE ON cit_koszt_kapitalu
WHEN NEW.id IS NOT OLD.id OR NEW.rok IS NOT OLD.rok OR NEW.roznica_id IS NOT OLD.roznica_id OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_koszt_kapitalu_usun BEFORE DELETE ON cit_koszt_kapitalu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_koszt_kapitalu_podmiana_wstaw BEFORE INSERT ON cit_koszt_kapitalu
WHEN EXISTS (SELECT 1 FROM cit_koszt_kapitalu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_koszt_kapitalu_podmiana_zmiana BEFORE UPDATE ON cit_koszt_kapitalu
WHEN EXISTS (SELECT 1 FROM cit_koszt_kapitalu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_koszt_kapitalu_cofa BEFORE INSERT ON cit_koszt_kapitalu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_koszt_kapitalu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_cit_koszt_kapitalu_czynny BEFORE INSERT ON cit_koszt_kapitalu
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_koszt_kapitalu s WHERE s.rok IS NEW.rok AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_koszt_kapitalu c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Zwrot wkładu. Zwroty się sumuje, żeby razem nie przekroczyły wkładu. Przychód to różnica spoza ksiąg, jeśli wypadł.
CREATE TABLE cit_zwrot_doplaty (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wklad_id INTEGER NOT NULL REFERENCES cit_wklad_kapitalu (id),
  dzien_zwrotu TEXT NOT NULL CHECK (date(dzien_zwrotu) IS dzien_zwrotu),
  zwrocono_gr INTEGER NOT NULL CHECK (zwrocono_gr > 0),
  przychod_roznica_id INTEGER REFERENCES roznica_podatkowa (id),
  cofa_id INTEGER UNIQUE REFERENCES cit_zwrot_doplaty (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_zwrot_doplaty_zmiana BEFORE UPDATE ON cit_zwrot_doplaty
WHEN NEW.id IS NOT OLD.id OR NEW.wklad_id IS NOT OLD.wklad_id OR NEW.dzien_zwrotu IS NOT OLD.dzien_zwrotu OR NEW.zwrocono_gr IS NOT OLD.zwrocono_gr OR NEW.przychod_roznica_id IS NOT OLD.przychod_roznica_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_zwrot_doplaty_usun BEFORE DELETE ON cit_zwrot_doplaty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_zwrot_doplaty_podmiana_wstaw BEFORE INSERT ON cit_zwrot_doplaty
WHEN EXISTS (SELECT 1 FROM cit_zwrot_doplaty p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_zwrot_doplaty_podmiana_zmiana BEFORE UPDATE ON cit_zwrot_doplaty
WHEN EXISTS (SELECT 1 FROM cit_zwrot_doplaty p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_zwrot_doplaty_cofa BEFORE INSERT ON cit_zwrot_doplaty
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_zwrot_doplaty o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
