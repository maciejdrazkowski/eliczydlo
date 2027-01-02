-- Okna procedur SME (art. 113b), OSS i IOSS: numer nadany przez urząd i państwa, w których procedura działa.
-- `vat_procedura` ma okno na procedurę, a `vat_procedura_panstwo` okno na państwo w obrębie numeru.
-- Procedury OSS i IOSS używają tych samych tabel, bez zmiany schematu.
CREATE TABLE vat_procedura (
  id INTEGER PRIMARY KEY AUTOINCREMENT, procedura TEXT NOT NULL CHECK (procedura IN ('sme','oss','ioss')),
  numer TEXT, posrednik TEXT, panstwo TEXT, data_zgloszenia TEXT, uprzednie_powiadomienie TEXT,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL,
  CHECK (data_zgloszenia IS NULL OR date(data_zgloszenia) IS data_zgloszenia),
  CHECK (uprzednie_powiadomienie IS NULL OR date(uprzednie_powiadomienie) IS uprzednie_powiadomienie)) STRICT;
CREATE TABLE vat_procedura_panstwo (
  id INTEGER PRIMARY KEY AUTOINCREMENT, procedura_id INTEGER NOT NULL REFERENCES vat_procedura (id), panstwo TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TRIGGER trg_vat_procedura_usun BEFORE DELETE ON vat_procedura
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_procedura_okno_wstaw BEFORE INSERT ON vat_procedura
WHEN EXISTS (SELECT 1 FROM vat_procedura p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.procedura IS NEW.procedura)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_vat_procedura_okno_zmiana BEFORE UPDATE ON vat_procedura
WHEN EXISTS (SELECT 1 FROM vat_procedura p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.procedura IS NEW.procedura)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_vat_procedura_panstwo_usun BEFORE DELETE ON vat_procedura_panstwo
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_procedura_panstwo_okno_wstaw BEFORE INSERT ON vat_procedura_panstwo
WHEN EXISTS (SELECT 1 FROM vat_procedura_panstwo p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.procedura_id IS NEW.procedura_id AND p.panstwo IS NEW.panstwo)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_vat_procedura_panstwo_okno_zmiana BEFORE UPDATE ON vat_procedura_panstwo
WHEN EXISTS (SELECT 1 FROM vat_procedura_panstwo p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.procedura_id IS NEW.procedura_id AND p.panstwo IS NEW.panstwo)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
