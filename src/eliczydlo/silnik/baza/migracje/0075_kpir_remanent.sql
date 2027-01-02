-- Spis z natury (N03-1-4). Nagłówek jest dokumentem, a składniki są jego pozycjami w tej samej transakcji.
-- Zatwierdzony spis się nie zmienia, poprawka to nowy wiersz z `koryguje_id`. Wyzwalacze wygenerowano
-- z `TABELE['remanent']`. Pusty spis i spis przejęty zatwierdzają się bez pozycji, więc wyzwalacza pustego zatwierdzenia nie ma.
CREATE TABLE remanent (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('poczatek_roku','koniec_roku','rozpoczecie','utrata_ryczaltu','zmiana_wspolnika','zmiana_udzialow','likwidacja','miesieczny','zarzadzony')),
  zakonczono TEXT CHECK (date(zakonczono) IS zakonczono),      -- NULL tylko w spisie przeniesionym
  wskaznik_ubocznych TEXT,                                     -- NULL = ceny zakupu
  pomniejszenie_22p_gr INTEGER NOT NULL, pomniejszenie_niezaplacone_gr INTEGER NOT NULL,
  wartosc_gr INTEGER NOT NULL,
  przejety_z_id INTEGER REFERENCES remanent (id),              -- spis z 31 grudnia wpisany na 1 stycznia
  wycofany INTEGER NOT NULL CHECK (wycofany IN (0,1)),
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),   -- NULL = przeniesiony albo przejęty
  koryguje_id INTEGER UNIQUE REFERENCES remanent (id), powod_korekty TEXT,
  zatwierdzono TEXT, utworzono TEXT NOT NULL,
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE TABLE remanent_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, remanent_id INTEGER NOT NULL REFERENCES remanent (id), numer INTEGER NOT NULL,
  rodzaj TEXT CHECK (rodzaj IN ('towar','material','wyrob','odpad','produkcja_uslug','wartosc_dewizowa','zwierze','obcy')),  -- NULL = przeniesiona
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''), jednostka_miary TEXT NOT NULL, ilosc TEXT NOT NULL,
  cena_pierwotna TEXT, cena_biezaca TEXT, materialy_bezposrednie TEXT, kurs_sredni TEXT,
  gatunek TEXT, grupa TEXT, waga TEXT, wlasciciel TEXT, stawka_vat TEXT,
  wartosc_gr INTEGER NOT NULL, utworzono TEXT NOT NULL, UNIQUE (remanent_id, numer)) STRICT;
CREATE TRIGGER trg_remanent_zmiana BEFORE UPDATE ON remanent
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.dzien IS NOT OLD.dzien OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.zakonczono IS NOT OLD.zakonczono OR NEW.wskaznik_ubocznych IS NOT OLD.wskaznik_ubocznych OR NEW.pomniejszenie_22p_gr IS NOT OLD.pomniejszenie_22p_gr OR NEW.pomniejszenie_niezaplacone_gr IS NOT OLD.pomniejszenie_niezaplacone_gr OR NEW.wartosc_gr IS NOT OLD.wartosc_gr OR NEW.przejety_z_id IS NOT OLD.przejety_z_id OR NEW.wycofany IS NOT OLD.wycofany OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_remanent_usun BEFORE DELETE ON remanent
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_remanent_wstaw BEFORE INSERT ON remanent
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_remanent_pozycja_wstaw BEFORE INSERT ON remanent_pozycja
WHEN EXISTS (SELECT 1 FROM remanent h WHERE h.id = NEW.remanent_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_remanent_pozycja_zmiana BEFORE UPDATE ON remanent_pozycja
WHEN EXISTS (SELECT 1 FROM remanent h WHERE h.id = OLD.remanent_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM remanent h WHERE h.id = NEW.remanent_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_remanent_pozycja_usun BEFORE DELETE ON remanent_pozycja
WHEN EXISTS (SELECT 1 FROM remanent h WHERE h.id = OLD.remanent_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_remanent_pusty BEFORE UPDATE OF zatwierdzono ON remanent
WHEN NEW.zatwierdzono IS NOT NULL AND NEW.rodzaj IS NULL AND NOT EXISTS (SELECT 1 FROM remanent_pozycja x WHERE x.remanent_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_pusty|Zapisu bez pozycji nie zatwierdza się.'); END;
CREATE TRIGGER trg_remanent_podmiana_wstaw BEFORE INSERT ON remanent
WHEN EXISTS (SELECT 1 FROM remanent p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_remanent_podmiana_zmiana BEFORE UPDATE ON remanent
WHEN EXISTS (SELECT 1 FROM remanent p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_remanent_zamkniety BEFORE UPDATE OF zatwierdzono ON remanent
WHEN NEW.zatwierdzono IS NOT NULL AND EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir') AND z.cofa_id IS NULL
    AND NEW.dzien BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;