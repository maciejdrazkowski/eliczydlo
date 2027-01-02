-- Powiązania dekretów dokumentów z rolą: każdy dekret faktury i listy, ślad wpłat z wyciągu i zaliczek.
-- Dekret bez wiersza tu jest zwykłym dekretem ręcznym. Cofnięcie zostawia wiersz, a storno robi usługa dekretu.
CREATE TABLE dekret_pomocniczy_faktury (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dekret_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id),
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id), faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  rola TEXT NOT NULL CHECK (rola IN ('glowny','wplata_zaliczki','rozliczenie_zaliczek')),
  prawo_do_odliczenia TEXT CHECK (prawo_do_odliczenia IN ('PELNE','CZESCIOWE','BRAK')),  -- NULL = sprzedaż albo przeniesiony bez zapisu
  proporcja TEXT, w_tym_netto_gr INTEGER, srodek_trwaly INTEGER CHECK (srodek_trwaly IN (0,1)), utworzono TEXT NOT NULL,
  CHECK ((faktura_sprzedazy_id IS NULL) <> (faktura_zakupu_id IS NULL)),
  CHECK (prawo_do_odliczenia IS NULL OR (faktura_zakupu_id IS NOT NULL AND rola = 'glowny'))) STRICT;
CREATE INDEX ix_dekret_faktury_sprzedaz ON dekret_pomocniczy_faktury (faktura_sprzedazy_id, rola);
CREATE INDEX ix_dekret_faktury_zakup ON dekret_pomocniczy_faktury (faktura_zakupu_id, rola);

-- Dekret różnicy kursowej i dekret zapłaty, który ją wywołał. Oba wskazują się nawzajem jednym wierszem.
CREATE TABLE dekret_roznicy_zaplaty (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dekret_roznicy_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id),
  dekret_zaplaty_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id), utworzono TEXT NOT NULL) STRICT;

-- Ślad pozycji wyciągu albo zapłaty w dekrecie. Ważny, dopóki dekret_id jest czynny.
CREATE TABLE wyciag_pozycja_dekret (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pozycja_id INTEGER REFERENCES wyciag_pozycja (id),  -- NULL = zapłata bez wyciągu
  zaplata_id INTEGER REFERENCES zaplata (id),         -- NULL = przeniesiony bez wskazania zapłaty
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id), faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  rozrachunek_id INTEGER REFERENCES rozrachunek (id),   -- NULL = wpłata zaliczki, która nie ma rozrachunku
  zapis_id INTEGER NOT NULL REFERENCES zapis (id),
  dekret_id INTEGER NOT NULL REFERENCES dekret (id), dekret_roznicy_id INTEGER REFERENCES dekret (id), -- NULL = bez różnicy
  w_tym_kwota_gr INTEGER NOT NULL CHECK (w_tym_kwota_gr > 0), utworzono TEXT NOT NULL,
  CHECK ((faktura_sprzedazy_id IS NULL) <> (faktura_zakupu_id IS NULL)),
  CHECK (pozycja_id IS NOT NULL OR zaplata_id IS NOT NULL)) STRICT;

-- Zaliczka zakupu: wpłata na dostawcę i jej rozliczenie fakturą. Rozliczenie to cofnięcie wiersza i nowy wiersz.
CREATE TABLE zaliczka_zakupu (
  id INTEGER PRIMARY KEY AUTOINCREMENT, faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
  dekret_id INTEGER NOT NULL REFERENCES dekret (id), rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
  konto_id INTEGER NOT NULL REFERENCES konto (id), w_tym_kwota_gr INTEGER NOT NULL CHECK (w_tym_kwota_gr > 0),  -- na koncie zaliczek
  prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('PELNE','CZESCIOWE','BRAK')), proporcja TEXT,
  srodek_trwaly INTEGER NOT NULL CHECK (srodek_trwaly IN (0,1)),
  rozliczona_faktura_id INTEGER REFERENCES faktura_zakupu (id), dekret_rozliczenia_id INTEGER REFERENCES dekret (id), -- NULL = nierozliczona
  cofa_id INTEGER UNIQUE REFERENCES zaliczka_zakupu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((rozliczona_faktura_id IS NULL) = (dekret_rozliczenia_id IS NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- Zwrot albo dopłata zaliczki z przelewu. Cofnięcie zostaje wierszem z `cofa_id`.
CREATE TABLE zaliczka_ruch_wyciagu (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
  dekret_id INTEGER NOT NULL REFERENCES dekret (id), faktura_sprzedazy_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zwrot','doplata')), w_tym_kwota_gr INTEGER NOT NULL CHECK (w_tym_kwota_gr > 0),
  cofa_id INTEGER UNIQUE REFERENCES zaliczka_ruch_wyciagu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- Dekret listy płac wolno wpisać ponownie po storno poprzedniego. Wyzwalacz z migracji 0043 blokował to na zawsze.
DROP TRIGGER trg_lista_plac_dopinane_dekret_id;
CREATE TRIGGER trg_lista_plac_dopinane_dekret_id BEFORE UPDATE OF dekret_id ON lista_plac
WHEN OLD.dekret_id IS NOT NULL AND NEW.dekret_id IS NOT OLD.dekret_id
  AND NOT EXISTS (SELECT 1 FROM dekret s WHERE s.koryguje_id = OLD.dekret_id AND s.rodzaj_zapisu = 'storno')
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Dekret listy zmienia się tylko po storno poprzedniego.'); END;

-- Wyzwalacze tabel: wynik wyzwalacze() z klasy.
-- WYZWALACZE-START
CREATE TRIGGER trg_dekret_pomocniczy_faktury_zmiana BEFORE UPDATE ON dekret_pomocniczy_faktury
WHEN NEW.id IS NOT OLD.id OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.rola IS NOT OLD.rola OR NEW.prawo_do_odliczenia IS NOT OLD.prawo_do_odliczenia OR NEW.proporcja IS NOT OLD.proporcja OR NEW.w_tym_netto_gr IS NOT OLD.w_tym_netto_gr OR NEW.srodek_trwaly IS NOT OLD.srodek_trwaly OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_pomocniczy_faktury_usun BEFORE DELETE ON dekret_pomocniczy_faktury
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_dekret_pomocniczy_faktury_podmiana_wstaw BEFORE INSERT ON dekret_pomocniczy_faktury
WHEN EXISTS (SELECT 1 FROM dekret_pomocniczy_faktury p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_pomocniczy_faktury_podmiana_zmiana BEFORE UPDATE ON dekret_pomocniczy_faktury
WHEN EXISTS (SELECT 1 FROM dekret_pomocniczy_faktury p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_roznicy_zaplaty_zmiana BEFORE UPDATE ON dekret_roznicy_zaplaty
WHEN NEW.id IS NOT OLD.id OR NEW.dekret_roznicy_id IS NOT OLD.dekret_roznicy_id OR NEW.dekret_zaplaty_id IS NOT OLD.dekret_zaplaty_id OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_roznicy_zaplaty_usun BEFORE DELETE ON dekret_roznicy_zaplaty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_dekret_roznicy_zaplaty_podmiana_wstaw BEFORE INSERT ON dekret_roznicy_zaplaty
WHEN EXISTS (SELECT 1 FROM dekret_roznicy_zaplaty p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_roznicy_zaplaty_podmiana_zmiana BEFORE UPDATE ON dekret_roznicy_zaplaty
WHEN EXISTS (SELECT 1 FROM dekret_roznicy_zaplaty p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_dekret_zmiana BEFORE UPDATE ON wyciag_pozycja_dekret
WHEN NEW.id IS NOT OLD.id OR NEW.pozycja_id IS NOT OLD.pozycja_id OR NEW.zaplata_id IS NOT OLD.zaplata_id OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.rozrachunek_id IS NOT OLD.rozrachunek_id OR NEW.zapis_id IS NOT OLD.zapis_id OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.dekret_roznicy_id IS NOT OLD.dekret_roznicy_id OR NEW.w_tym_kwota_gr IS NOT OLD.w_tym_kwota_gr OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_dekret_usun BEFORE DELETE ON wyciag_pozycja_dekret
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wyciag_pozycja_dekret_podmiana_wstaw BEFORE INSERT ON wyciag_pozycja_dekret
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja_dekret p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_dekret_podmiana_zmiana BEFORE UPDATE ON wyciag_pozycja_dekret
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja_dekret p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_zakupu_zmiana BEFORE UPDATE ON zaliczka_zakupu
WHEN NEW.id IS NOT OLD.id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.rozrachunek_id IS NOT OLD.rozrachunek_id OR NEW.konto_id IS NOT OLD.konto_id OR NEW.w_tym_kwota_gr IS NOT OLD.w_tym_kwota_gr OR NEW.prawo_do_odliczenia IS NOT OLD.prawo_do_odliczenia OR NEW.proporcja IS NOT OLD.proporcja OR NEW.srodek_trwaly IS NOT OLD.srodek_trwaly OR NEW.rozliczona_faktura_id IS NOT OLD.rozliczona_faktura_id OR NEW.dekret_rozliczenia_id IS NOT OLD.dekret_rozliczenia_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_zakupu_usun BEFORE DELETE ON zaliczka_zakupu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zaliczka_zakupu_podmiana_wstaw BEFORE INSERT ON zaliczka_zakupu
WHEN EXISTS (SELECT 1 FROM zaliczka_zakupu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_zakupu_podmiana_zmiana BEFORE UPDATE ON zaliczka_zakupu
WHEN EXISTS (SELECT 1 FROM zaliczka_zakupu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_zakupu_cofa BEFORE INSERT ON zaliczka_zakupu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zaliczka_zakupu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_zaliczka_zakupu_czynny BEFORE INSERT ON zaliczka_zakupu
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM zaliczka_zakupu s WHERE s.faktura_zakupu_id IS NEW.faktura_zakupu_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM zaliczka_zakupu c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_zaliczka_ruch_wyciagu_zmiana BEFORE UPDATE ON zaliczka_ruch_wyciagu
WHEN NEW.id IS NOT OLD.id OR NEW.pozycja_id IS NOT OLD.pozycja_id OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.w_tym_kwota_gr IS NOT OLD.w_tym_kwota_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_ruch_wyciagu_usun BEFORE DELETE ON zaliczka_ruch_wyciagu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zaliczka_ruch_wyciagu_podmiana_wstaw BEFORE INSERT ON zaliczka_ruch_wyciagu
WHEN EXISTS (SELECT 1 FROM zaliczka_ruch_wyciagu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_ruch_wyciagu_podmiana_zmiana BEFORE UPDATE ON zaliczka_ruch_wyciagu
WHEN EXISTS (SELECT 1 FROM zaliczka_ruch_wyciagu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaliczka_ruch_wyciagu_cofa BEFORE INSERT ON zaliczka_ruch_wyciagu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zaliczka_ruch_wyciagu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_zaliczka_ruch_wyciagu_czynny BEFORE INSERT ON zaliczka_ruch_wyciagu
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM zaliczka_ruch_wyciagu s WHERE s.pozycja_id IS NEW.pozycja_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM zaliczka_ruch_wyciagu c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
