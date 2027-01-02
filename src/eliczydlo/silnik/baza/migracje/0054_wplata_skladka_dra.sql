-- Podział wpłaty raty ZUS_DRA na składki. Wiersze dopisuje i stornuje usługa raty razem z wpłatą.
-- Wpłata bez podziału nie ma wierszy. Usługa raty odmawia takiej wpłaty, gdy część należności jest większa od zera.
CREATE TABLE decyzja_organu_wplata_skladka (
  id INTEGER PRIMARY KEY AUTOINCREMENT, wplata_id INTEGER NOT NULL REFERENCES decyzja_organu_wplata (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('spoleczne','zdrowotna','fp-fs','platnika')),
  osoba_id INTEGER REFERENCES osoba (id),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr <> 0), utworzono TEXT NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES decyzja_organu_wplata_skladka (id), powod_korekty TEXT,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)), CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;

-- Wyzwalacze z generatora wzorców bazy dla opisu ZAPIS bez pozycji.
-- decyzja_organu_wplata_skladka
CREATE TRIGGER trg_decyzja_organu_wplata_skladka_zmiana BEFORE UPDATE ON decyzja_organu_wplata_skladka
WHEN NEW.id IS NOT OLD.id OR NEW.wplata_id IS NOT OLD.wplata_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.utworzono IS NOT OLD.utworzono OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_skladka_usun BEFORE DELETE ON decyzja_organu_wplata_skladka
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_skladka_storno BEFORE INSERT ON decyzja_organu_wplata_skladka
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM decyzja_organu_wplata_skladka o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_skladka_podmiana_wstaw BEFORE INSERT ON decyzja_organu_wplata_skladka
WHEN EXISTS (SELECT 1 FROM decyzja_organu_wplata_skladka p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_skladka_podmiana_zmiana BEFORE UPDATE ON decyzja_organu_wplata_skladka
WHEN EXISTS (SELECT 1 FROM decyzja_organu_wplata_skladka p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
