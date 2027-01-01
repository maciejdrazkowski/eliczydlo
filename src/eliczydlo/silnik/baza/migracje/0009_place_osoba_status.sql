-- Statusy osób płatnika (renta, emerytura, niepełnosprawność, FEP) i stopa wypadkowa. Klasa OKNO: wpisu nie usuwa się.
-- Wycofany status zostaje w bazie z numerem wycofania w kluczu, więc nie blokuje poprawnego wpisu o tym samym okresie.
CREATE TABLE osoba_status (
  id INTEGER PRIMARY KEY AUTOINCREMENT, osoba_id INTEGER NOT NULL REFERENCES osoba (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('emerytura_renta','niepelnosprawnosc_tytul','niepelnosprawnosc_orzeczenie','fep')),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),   -- NULL = do odwołania
  wartosc TEXT NOT NULL, podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),
  wycofany_nr INTEGER NOT NULL DEFAULT 0,          -- 0 = czynny; po wycofaniu id tego wiersza
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj='emerytura_renta' AND wartosc IN ('0','1','2')) OR (rodzaj='niepelnosprawnosc_tytul' AND wartosc IN ('0','1','2','3','4'))
    OR (rodzaj='niepelnosprawnosc_orzeczenie' AND wartosc IN ('lekki','umiarkowany','znaczny')) OR (rodzaj='fep' AND wartosc='1'))) STRICT;
CREATE TABLE stopa_wypadkowa_platnika (
  id INTEGER PRIMARY KEY AUTOINCREMENT, od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK (date("do") IS "do"),   -- NULL = nadal
  stopa TEXT NOT NULL,                              -- ułamek, 0.0167
  podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''), utworzono TEXT NOT NULL,
  CHECK ("do" IS NULL OR "do" >= od)) STRICT;
CREATE TRIGGER trg_osoba_status_usun BEFORE DELETE ON osoba_status
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_osoba_status_okno_wstaw BEFORE INSERT ON osoba_status
WHEN EXISTS (SELECT 1 FROM osoba_status p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.osoba_id IS NEW.osoba_id AND p.rodzaj IS NEW.rodzaj AND p.wycofany_nr IS NEW.wycofany_nr)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_osoba_status_okno_zmiana BEFORE UPDATE ON osoba_status
WHEN EXISTS (SELECT 1 FROM osoba_status p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.osoba_id IS NEW.osoba_id AND p.rodzaj IS NEW.rodzaj AND p.wycofany_nr IS NEW.wycofany_nr)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_stopa_wypadkowa_platnika_usun BEFORE DELETE ON stopa_wypadkowa_platnika
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_stopa_wypadkowa_platnika_okno_wstaw BEFORE INSERT ON stopa_wypadkowa_platnika
WHEN EXISTS (SELECT 1 FROM stopa_wypadkowa_platnika p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_stopa_wypadkowa_platnika_okno_zmiana BEFORE UPDATE ON stopa_wypadkowa_platnika
WHEN EXISTS (SELECT 1 FROM stopa_wypadkowa_platnika p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
