-- Obciążenie udziałów: zastaw albo użytkowanie części udziałów wspólnika na rzecz jednej osoby.
-- Okno trwa, dopóki `do` jest puste. Zakończenie wpisuje `do`, a wpisu nie usuwa się.
CREATE TABLE udzial_obciazenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  udzialowiec_id INTEGER NOT NULL REFERENCES udzialowiec (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zastaw','uzytkowanie')),
  na_rzecz TEXT NOT NULL CHECK (trim(na_rzecz) <> ''),
  liczba INTEGER NOT NULL CHECK (liczba > 0),
  prawo_glosu INTEGER NOT NULL CHECK (prawo_glosu IN (0,1)),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL
) STRICT;

CREATE TRIGGER trg_udzial_obciazenie_usun BEFORE DELETE ON udzial_obciazenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_udzial_obciazenie_okno_wstaw BEFORE INSERT ON udzial_obciazenie
WHEN EXISTS (SELECT 1 FROM udzial_obciazenie p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.udzialowiec_id IS NEW.udzialowiec_id AND p.rodzaj IS NEW.rodzaj AND p.na_rzecz IS NEW.na_rzecz)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_udzial_obciazenie_okno_zmiana BEFORE UPDATE ON udzial_obciazenie
WHEN EXISTS (SELECT 1 FROM udzial_obciazenie p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.udzialowiec_id IS NEW.udzialowiec_id AND p.rodzaj IS NEW.rodzaj AND p.na_rzecz IS NEW.na_rzecz)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
