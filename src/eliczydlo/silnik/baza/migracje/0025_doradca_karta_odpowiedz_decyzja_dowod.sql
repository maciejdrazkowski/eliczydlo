CREATE TABLE doradca_odpowiedz (              -- odpowiedzi na pytania karty; liczy się ostatni wiersz faktu
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  karta TEXT NOT NULL CHECK (trim(karta) <> ''), klucz TEXT NOT NULL CHECK (trim(klucz) <> ''),
  fakt TEXT NOT NULL CHECK (trim(fakt) <> ''), wartosc TEXT NOT NULL CHECK (trim(wartosc) <> ''),
  utworzono TEXT NOT NULL) STRICT;
CREATE INDEX ix_doradca_odpowiedz ON doradca_odpowiedz (karta, klucz, fakt, id);
CREATE TABLE doradca_decyzja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  karta TEXT NOT NULL CHECK (trim(karta) <> ''), klucz TEXT NOT NULL CHECK (trim(klucz) <> ''),
  nr INTEGER NOT NULL CHECK (nr >= 1),        -- kolejny numer decyzji w sprawie
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wybrane','odlozone','nie_dotyczy','zakonczone','przywrocone')),
  wyjscie TEXT,                               -- NULL = decyzja bez wyboru wyjścia
  przypomnij_od TEXT CHECK (date(przypomnij_od) IS przypomnij_od),   -- NULL = nie odłożono
  uzasadnienie TEXT NOT NULL DEFAULT '',
  kod_stanu TEXT NOT NULL CHECK (length(kod_stanu) = 16),
  obraz TEXT NOT NULL CHECK (json_valid(obraz)), utworzono TEXT NOT NULL,
  CHECK ((rodzaj = 'wybrane') = (wyjscie IS NOT NULL)),
  CHECK ((rodzaj = 'odlozone') = (przypomnij_od IS NOT NULL)),
  UNIQUE (karta, klucz, nr)) STRICT;
CREATE TABLE doradca_dowod (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  decyzja_id INTEGER NOT NULL REFERENCES doradca_decyzja (id),
  dowod TEXT NOT NULL CHECK (trim(dowod) <> ''),   -- kod dowodu z karty, np. d1
  plik_id INTEGER NOT NULL REFERENCES plik (id), utworzono TEXT NOT NULL,
  cofa_id INTEGER UNIQUE REFERENCES doradca_dowod (id),   -- NULL = zwykły wpis
  powod_cofniecia TEXT,                                   -- NULL = zwykły wpis
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- doradca_odpowiedz
CREATE TRIGGER trg_doradca_odpowiedz_zmiana BEFORE UPDATE ON doradca_odpowiedz
WHEN NEW.id IS NOT OLD.id OR NEW.karta IS NOT OLD.karta OR NEW.klucz IS NOT OLD.klucz OR NEW.fakt IS NOT OLD.fakt OR NEW.wartosc IS NOT OLD.wartosc OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_odpowiedz_usun BEFORE DELETE ON doradca_odpowiedz
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_odpowiedz_podmiana_wstaw BEFORE INSERT ON doradca_odpowiedz
WHEN EXISTS (SELECT 1 FROM doradca_odpowiedz p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_odpowiedz_podmiana_zmiana BEFORE UPDATE ON doradca_odpowiedz
WHEN EXISTS (SELECT 1 FROM doradca_odpowiedz p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- doradca_decyzja
CREATE TRIGGER trg_doradca_decyzja_zmiana BEFORE UPDATE ON doradca_decyzja
WHEN NEW.id IS NOT OLD.id OR NEW.karta IS NOT OLD.karta OR NEW.klucz IS NOT OLD.klucz OR NEW.nr IS NOT OLD.nr OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.wyjscie IS NOT OLD.wyjscie OR NEW.przypomnij_od IS NOT OLD.przypomnij_od OR NEW.uzasadnienie IS NOT OLD.uzasadnienie OR NEW.kod_stanu IS NOT OLD.kod_stanu OR NEW.obraz IS NOT OLD.obraz OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_decyzja_usun BEFORE DELETE ON doradca_decyzja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_decyzja_podmiana_wstaw BEFORE INSERT ON doradca_decyzja
WHEN EXISTS (SELECT 1 FROM doradca_decyzja p WHERE (p.id = NEW.id OR (p.karta = NEW.karta AND p.klucz = NEW.klucz AND p.nr = NEW.nr)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_decyzja_podmiana_zmiana BEFORE UPDATE ON doradca_decyzja
WHEN EXISTS (SELECT 1 FROM doradca_decyzja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.karta = NEW.karta AND p.klucz = NEW.klucz AND p.nr = NEW.nr)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- doradca_dowod
CREATE TRIGGER trg_doradca_dowod_zmiana BEFORE UPDATE ON doradca_dowod
WHEN NEW.id IS NOT OLD.id OR NEW.decyzja_id IS NOT OLD.decyzja_id OR NEW.dowod IS NOT OLD.dowod OR NEW.plik_id IS NOT OLD.plik_id OR NEW.utworzono IS NOT OLD.utworzono OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_dowod_usun BEFORE DELETE ON doradca_dowod
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_dowod_podmiana_wstaw BEFORE INSERT ON doradca_dowod
WHEN EXISTS (SELECT 1 FROM doradca_dowod p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_dowod_podmiana_zmiana BEFORE UPDATE ON doradca_dowod
WHEN EXISTS (SELECT 1 FROM doradca_dowod p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_dowod_cofa BEFORE INSERT ON doradca_dowod
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM doradca_dowod o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_doradca_dowod_czynny BEFORE INSERT ON doradca_dowod
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM doradca_dowod s WHERE s.decyzja_id IS NEW.decyzja_id AND s.dowod IS NEW.dowod AND s.plik_id IS NEW.plik_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM doradca_dowod c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
