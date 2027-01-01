-- Wersje propozycji miesiąca. Każda wersja jest zapisem, więc wpis raz zapisany zostaje bez zmian.
CREATE TABLE doradca_wersja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  miesiac TEXT NOT NULL CHECK (date(miesiac || '-01') IS miesiac || '-01'),
  numer INTEGER NOT NULL CHECK (numer > 0),
  skrot TEXT NOT NULL CHECK (length(skrot) = 64),
  powod TEXT NOT NULL CHECK (powod IN ('policzona','wybor','notatka','powrot','przyjecie')),
  powrot_do_id INTEGER REFERENCES doradca_wersja (id),
  utworzono TEXT NOT NULL,
  UNIQUE (miesiac, numer), CHECK ((powod = 'powrot') = (powrot_do_id IS NOT NULL))) STRICT;

CREATE TRIGGER trg_doradca_wersja_zmiana BEFORE UPDATE ON doradca_wersja
WHEN NEW.id IS NOT OLD.id OR NEW.miesiac IS NOT OLD.miesiac OR NEW.numer IS NOT OLD.numer OR NEW.skrot IS NOT OLD.skrot OR NEW.powod IS NOT OLD.powod OR NEW.powrot_do_id IS NOT OLD.powrot_do_id OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_wersja_usun BEFORE DELETE ON doradca_wersja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_wersja_podmiana_wstaw BEFORE INSERT ON doradca_wersja
WHEN EXISTS (SELECT 1 FROM doradca_wersja p WHERE (p.id = NEW.id OR (p.miesiac = NEW.miesiac AND p.numer = NEW.numer)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_wersja_podmiana_zmiana BEFORE UPDATE ON doradca_wersja
WHEN EXISTS (SELECT 1 FROM doradca_wersja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.miesiac = NEW.miesiac AND p.numer = NEW.numer)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Pozycja wersji. Kod NULL znaczy brak decyzji albo pozycję zablokowaną, a notatka NULL znaczy brak notatki.
CREATE TABLE doradca_wersja_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, wersja_id INTEGER NOT NULL REFERENCES doradca_wersja (id),
  zrodlo TEXT NOT NULL, pozycja TEXT NOT NULL, nazwa TEXT NOT NULL,
  grupa TEXT NOT NULL CHECK (grupa IN ('odpowiedz','sprawdz','zablokowane','gotowe')),
  kod TEXT,
  wybral_czlowiek INTEGER NOT NULL CHECK (wybral_czlowiek IN (0,1)),
  odlozona INTEGER NOT NULL CHECK (odlozona IN (0,1)),
  zgoda INTEGER NOT NULL CHECK (zgoda IN (0,1)),
  skrot_danych TEXT NOT NULL, notatka TEXT,
  koszt_gr INTEGER, vat_gr INTEGER,
  opis_skutku TEXT,
  utworzono TEXT NOT NULL, UNIQUE (wersja_id, zrodlo, pozycja)) STRICT;

CREATE TRIGGER trg_doradca_wersja_pozycja_zmiana BEFORE UPDATE ON doradca_wersja_pozycja
WHEN NEW.id IS NOT OLD.id OR NEW.wersja_id IS NOT OLD.wersja_id OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.pozycja IS NOT OLD.pozycja OR NEW.nazwa IS NOT OLD.nazwa OR NEW.grupa IS NOT OLD.grupa OR NEW.kod IS NOT OLD.kod OR NEW.wybral_czlowiek IS NOT OLD.wybral_czlowiek OR NEW.odlozona IS NOT OLD.odlozona OR NEW.zgoda IS NOT OLD.zgoda OR NEW.skrot_danych IS NOT OLD.skrot_danych OR NEW.notatka IS NOT OLD.notatka OR NEW.koszt_gr IS NOT OLD.koszt_gr OR NEW.vat_gr IS NOT OLD.vat_gr OR NEW.opis_skutku IS NOT OLD.opis_skutku OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_wersja_pozycja_usun BEFORE DELETE ON doradca_wersja_pozycja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_wersja_pozycja_podmiana_wstaw BEFORE INSERT ON doradca_wersja_pozycja
WHEN EXISTS (SELECT 1 FROM doradca_wersja_pozycja p WHERE (p.id = NEW.id OR (p.wersja_id = NEW.wersja_id AND p.zrodlo = NEW.zrodlo AND p.pozycja = NEW.pozycja)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_wersja_pozycja_podmiana_zmiana BEFORE UPDATE ON doradca_wersja_pozycja
WHEN EXISTS (SELECT 1 FROM doradca_wersja_pozycja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.wersja_id = NEW.wersja_id AND p.zrodlo = NEW.zrodlo AND p.pozycja = NEW.pozycja)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Kwota wersji. Kwota NULL znaczy nieznaną, a wtedy powód musi być podany. Przy znanej kwocie powodu nie ma.
CREATE TABLE doradca_wersja_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT, wersja_id INTEGER NOT NULL REFERENCES doradca_wersja (id),
  klucz TEXT NOT NULL, nazwa TEXT NOT NULL, kwota_gr INTEGER, powod TEXT,
  utworzono TEXT NOT NULL, UNIQUE (wersja_id, klucz), CHECK ((kwota_gr IS NULL) = (powod IS NOT NULL))) STRICT;

CREATE TRIGGER trg_doradca_wersja_kwota_zmiana BEFORE UPDATE ON doradca_wersja_kwota
WHEN NEW.id IS NOT OLD.id OR NEW.wersja_id IS NOT OLD.wersja_id OR NEW.klucz IS NOT OLD.klucz OR NEW.nazwa IS NOT OLD.nazwa OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.powod IS NOT OLD.powod OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_wersja_kwota_usun BEFORE DELETE ON doradca_wersja_kwota
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_wersja_kwota_podmiana_wstaw BEFORE INSERT ON doradca_wersja_kwota
WHEN EXISTS (SELECT 1 FROM doradca_wersja_kwota p WHERE (p.id = NEW.id OR (p.wersja_id = NEW.wersja_id AND p.klucz = NEW.klucz)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_wersja_kwota_podmiana_zmiana BEFORE UPDATE ON doradca_wersja_kwota
WHEN EXISTS (SELECT 1 FROM doradca_wersja_kwota p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.wersja_id = NEW.wersja_id AND p.klucz = NEW.klucz)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Przyjęcie wersji. Jedna wersja przyjęta jest raz, a kolejne przyjęcia tej samej wersji odrzuca baza.
CREATE TABLE doradca_przyjecie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, wersja_id INTEGER NOT NULL UNIQUE REFERENCES doradca_wersja (id),
  pozycji INTEGER NOT NULL CHECK (pozycji > 0), utworzono TEXT NOT NULL) STRICT;

CREATE TRIGGER trg_doradca_przyjecie_zmiana BEFORE UPDATE ON doradca_przyjecie
WHEN NEW.id IS NOT OLD.id OR NEW.wersja_id IS NOT OLD.wersja_id OR NEW.pozycji IS NOT OLD.pozycji OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_przyjecie_usun BEFORE DELETE ON doradca_przyjecie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_doradca_przyjecie_podmiana_wstaw BEFORE INSERT ON doradca_przyjecie
WHEN EXISTS (SELECT 1 FROM doradca_przyjecie p WHERE (p.id = NEW.id OR (p.wersja_id = NEW.wersja_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_doradca_przyjecie_podmiana_zmiana BEFORE UPDATE ON doradca_przyjecie
WHEN EXISTS (SELECT 1 FROM doradca_przyjecie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.wersja_id = NEW.wersja_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
