-- Odliczenia od dochodu w zeznaniu PIT: IKZE, związki, internet, darowizny i rehabilitacja.
-- Jeden wiersz to jeden wpis podatnika. Cofnięcie to osobny wiersz z `cofa_id`, a cofnięty wpis zostaje w bazie.
CREATE TABLE zeznanie_odliczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  osoba_id INTEGER REFERENCES osoba (id),                                 -- NULL = właściciel JDG
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ikze','zwiazki','internet','darowizna','rehabilitacja')),
  data TEXT CHECK (data IS NULL OR date(data) IS data),                   -- NULL = internet albo przeniesiony wpis bez dnia
  kwota_gr INTEGER CHECK (kwota_gr IS NULL OR kwota_gr >= 0),            -- NULL = darowizna krwi, kwotę liczy reguła
  litry TEXT,                                                             -- liczba dziesiętna, najwyżej 6 miejsc
  rodzaj_darowizny TEXT CHECK (rodzaj_darowizny IN ('pozytek','kult','krew','ksztalcenie','odbudowa','odrebna')),
  obdarowany TEXT,
  identyfikator_obdarowanego TEXT,
  kraj TEXT,                                                              -- NULL = krew albo przeniesiony bez kraju
  obdarowany_wylaczony INTEGER CHECK (obdarowany_wylaczony IN (0,1)),     -- NULL = brak odpowiedzi
  w_kosztach INTEGER CHECK (w_kosztach IN (0,1)),                         -- NULL = brak odpowiedzi
  rok_pierwszego INTEGER,
  rodzaj_rehabilitacji TEXT CHECK (rodzaj_rehabilitacji IN
    ('pieluchomajtki','przewodnik','pies_asystujacy','samochod','leki','bez_limitu')),
  dofinansowanie_gr INTEGER CHECK (dofinansowanie_gr IS NULL OR dofinansowanie_gr >= 0),
  orzeczenie INTEGER CHECK (orzeczenie IN (0,1)),
  dochod_osoby_w_limicie INTEGER CHECK (dochod_osoby_w_limicie IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES zeznanie_odliczenie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj = 'darowizna') = (rodzaj_darowizny IS NOT NULL)),
  CHECK ((rodzaj = 'internet') = (rok_pierwszego IS NOT NULL)),
  CHECK ((rodzaj = 'rehabilitacja') = (rodzaj_rehabilitacji IS NOT NULL)),
  CHECK ((rodzaj_darowizny IS 'krew') = (litry IS NOT NULL)),
  CHECK (kwota_gr IS NOT NULL OR litry IS NOT NULL OR cofa_id IS NOT NULL),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- wyzwalacze zeznanie_odliczenie: wynik wzorce.wyzwalacze() dla klasy DECYZJA
CREATE TRIGGER trg_zeznanie_odliczenie_zmiana BEFORE UPDATE ON zeznanie_odliczenie
WHEN NEW.id IS NOT OLD.id OR NEW.rok IS NOT OLD.rok OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.litry IS NOT OLD.litry OR NEW.rodzaj_darowizny IS NOT OLD.rodzaj_darowizny OR NEW.obdarowany IS NOT OLD.obdarowany OR NEW.identyfikator_obdarowanego IS NOT OLD.identyfikator_obdarowanego OR NEW.kraj IS NOT OLD.kraj OR NEW.obdarowany_wylaczony IS NOT OLD.obdarowany_wylaczony OR NEW.w_kosztach IS NOT OLD.w_kosztach OR NEW.rok_pierwszego IS NOT OLD.rok_pierwszego OR NEW.rodzaj_rehabilitacji IS NOT OLD.rodzaj_rehabilitacji OR NEW.dofinansowanie_gr IS NOT OLD.dofinansowanie_gr OR NEW.orzeczenie IS NOT OLD.orzeczenie OR NEW.dochod_osoby_w_limicie IS NOT OLD.dochod_osoby_w_limicie OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zeznanie_odliczenie_usun BEFORE DELETE ON zeznanie_odliczenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zeznanie_odliczenie_podmiana_wstaw BEFORE INSERT ON zeznanie_odliczenie
WHEN EXISTS (SELECT 1 FROM zeznanie_odliczenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zeznanie_odliczenie_podmiana_zmiana BEFORE UPDATE ON zeznanie_odliczenie
WHEN EXISTS (SELECT 1 FROM zeznanie_odliczenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zeznanie_odliczenie_cofa BEFORE INSERT ON zeznanie_odliczenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zeznanie_odliczenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_zeznanie_odliczenie_czynny BEFORE INSERT ON zeznanie_odliczenie
WHEN NEW.cofa_id IS NULL AND NEW.rok_pierwszego IS NOT NULL AND EXISTS (
    SELECT 1 FROM zeznanie_odliczenie s WHERE s.rodzaj IS NEW.rodzaj AND s.rok IS NEW.rok AND s.osoba_id IS NEW.osoba_id AND s.rok_pierwszego IS NOT NULL AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM zeznanie_odliczenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
