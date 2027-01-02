-- Księga udziałów: wspólnicy spółki z o.o. i ruchy ich udziałów. Ruch z `cofa_id` tylko cofa, a wycofany wspólnik zostaje.
-- Spółka jako wspólnik (udziały własne) ma `to_spolka = 1`, a takiego wiersza jest najwyżej jeden czynny.
CREATE TABLE udzialowiec (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  osoba_fizyczna INTEGER NOT NULL CHECK (osoba_fizyczna IN (0,1)),
  osoba_id INTEGER REFERENCES osoba (id),                  -- NULL: osoba prawna albo spoza kartoteki
  adres TEXT,                                              -- NULL przy spółce jako wspólniku
  to_spolka INTEGER NOT NULL DEFAULT 0 CHECK (to_spolka IN (0,1)),
  wycofano TEXT,
  utworzono TEXT NOT NULL,
  CHECK (osoba_id IS NULL OR osoba_fizyczna = 1)
) STRICT;
CREATE UNIQUE INDEX uq_udzialowiec_spolka ON udzialowiec (to_spolka) WHERE to_spolka = 1 AND wycofano IS NULL;

-- Ruch udziałów: objęcie, nabycie, zbycie, umorzenie i zmiana wartości. Zbycie to dwa wiersze z tym samym `obliczenie_id`.
-- Zbycie ma liczbę ujemną u zbywcy, a objęcie i nabycie dodatnią.
CREATE TABLE udzial_ruch (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  udzialowiec_id INTEGER NOT NULL REFERENCES udzialowiec (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('objecie','nabycie','zbycie','umorzenie','zmiana_wartosci')),
  dzien_czynnosci TEXT NOT NULL CHECK (date(dzien_czynnosci) IS dzien_czynnosci),
  dzien_skuteczny TEXT NOT NULL CHECK (date(dzien_skuteczny) IS dzien_skuteczny),
  liczba INTEGER NOT NULL CHECK (liczba <> 0),
  wartosc_nominalna_gr INTEGER NOT NULL,
  glosow_na_udzial INTEGER NOT NULL,
  mnoznik_dywidendy TEXT NOT NULL,
  uprzywilejowanie_likwidacja INTEGER NOT NULL CHECK (uprzywilejowanie_likwidacja IN (0,1)),
  kapital_rezerwowy INTEGER,                               -- tylko nabycie własnych udziałów w egzekucji; inaczej NULL
  zdarzenie_id INTEGER REFERENCES zdarzenie_podmiotu (id), -- NULL: ruch bez zdarzenia
  zmiana_id INTEGER REFERENCES zmiana_kapitalu (id),       -- NULL poza zmianą kapitału
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id), -- NULL przy objęciu sprzed początku reguły
  cofa_id INTEGER UNIQUE REFERENCES udzial_ruch (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)),
  CHECK (rodzaj IN ('objecie','nabycie') AND liczba > 0 OR rodzaj IN ('zbycie','umorzenie') AND liczba < 0
    OR rodzaj = 'zmiana_wartosci')
) STRICT;

-- Wyzwalacze z opisu tabeli: zmiana i usunięcie zablokowane, cofnięcie tylko raz.
CREATE TRIGGER trg_udzialowiec_usun BEFORE DELETE ON udzialowiec
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_udzial_ruch_zmiana BEFORE UPDATE ON udzial_ruch
WHEN NEW.id IS NOT OLD.id OR NEW.udzialowiec_id IS NOT OLD.udzialowiec_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.dzien_czynnosci IS NOT OLD.dzien_czynnosci OR NEW.dzien_skuteczny IS NOT OLD.dzien_skuteczny OR NEW.liczba IS NOT OLD.liczba OR NEW.wartosc_nominalna_gr IS NOT OLD.wartosc_nominalna_gr OR NEW.glosow_na_udzial IS NOT OLD.glosow_na_udzial OR NEW.mnoznik_dywidendy IS NOT OLD.mnoznik_dywidendy OR NEW.uprzywilejowanie_likwidacja IS NOT OLD.uprzywilejowanie_likwidacja OR NEW.kapital_rezerwowy IS NOT OLD.kapital_rezerwowy OR NEW.zdarzenie_id IS NOT OLD.zdarzenie_id OR NEW.zmiana_id IS NOT OLD.zmiana_id OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_udzial_ruch_usun BEFORE DELETE ON udzial_ruch
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_udzial_ruch_podmiana_wstaw BEFORE INSERT ON udzial_ruch
WHEN EXISTS (SELECT 1 FROM udzial_ruch p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_udzial_ruch_podmiana_zmiana BEFORE UPDATE ON udzial_ruch
WHEN EXISTS (SELECT 1 FROM udzial_ruch p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_udzial_ruch_cofa BEFORE INSERT ON udzial_ruch
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM udzial_ruch o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
