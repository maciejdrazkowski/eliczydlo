-- Rozrachunek to należność albo zobowiązanie otwarte zapisem na analityce zespołu 2. Wiersz się nie usuwa.
-- Rozliczenie zdejmuje kwotę z rozrachunku, a jego cofnięcie to storno z dniem. Oba idą do jednej tabeli.
CREATE TABLE rozrachunek (
  id INTEGER PRIMARY KEY AUTOINCREMENT, zapis_id INTEGER NOT NULL UNIQUE REFERENCES zapis (id),  -- zapis otwierający
  kontrahent_id INTEGER REFERENCES kontrahent (id),     -- NULL = pracownik, urząd albo nieustalony
  termin TEXT CHECK (termin IS NULL OR date(termin) IS termin),  -- NULL = nie podano
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;       -- wycofano = dekret otwierający ma storno
CREATE TABLE rozliczenie_rozrachunku (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
  zapis_id INTEGER NOT NULL REFERENCES zapis (id),      -- zapis, który zdjął kwotę
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien), kwota_gr INTEGER NOT NULL CHECK (kwota_gr <> 0),
  kwota_wal TEXT,                                       -- NULL = rozrachunek w złotych
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES rozliczenie_rozrachunku (id), powod_korekty TEXT, utworzono TEXT NOT NULL,
  CHECK (rodzaj_zapisu = 'storno' OR kwota_gr > 0),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_rozliczenie_storno ON rozliczenie_rozrachunku (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE INDEX ix_rozliczenie_rozrachunek ON rozliczenie_rozrachunku (rozrachunek_id, dzien);
CREATE INDEX ix_rozliczenie_zapis ON rozliczenie_rozrachunku (zapis_id);

-- Wyzwalacze obu tabel: wynik wyzwalacze() z klasy.
-- WYZWALACZE-START
CREATE TRIGGER trg_rozrachunek_usun BEFORE DELETE ON rozrachunek
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_rozliczenie_rozrachunku_zmiana BEFORE UPDATE ON rozliczenie_rozrachunku
WHEN NEW.id IS NOT OLD.id OR NEW.rozrachunek_id IS NOT OLD.rozrachunek_id OR NEW.zapis_id IS NOT OLD.zapis_id OR NEW.dzien IS NOT OLD.dzien OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rozliczenie_rozrachunku_usun BEFORE DELETE ON rozliczenie_rozrachunku
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_rozliczenie_rozrachunku_storno BEFORE INSERT ON rozliczenie_rozrachunku
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM rozliczenie_rozrachunku o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_rozliczenie_rozrachunku_podmiana_wstaw BEFORE INSERT ON rozliczenie_rozrachunku
WHEN EXISTS (SELECT 1 FROM rozliczenie_rozrachunku p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rozliczenie_rozrachunku_podmiana_zmiana BEFORE UPDATE ON rozliczenie_rozrachunku
WHEN EXISTS (SELECT 1 FROM rozliczenie_rozrachunku p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rozliczenie_rozrachunku_zamkniety BEFORE INSERT ON rozliczenie_rozrachunku
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('handlowe') AND z.cofa_id IS NULL
    AND NEW.dzien BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
