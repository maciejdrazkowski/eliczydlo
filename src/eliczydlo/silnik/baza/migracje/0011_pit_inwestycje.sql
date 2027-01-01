-- Zwolnienie dochodu ze strefy (SSE) i z decyzji o wsparciu (PSI). Kartoteka decyzji, kwoty miesięczne,
-- pomoc pozostała na 1 stycznia i utrata zwolnienia. Cofnięcie to osobny wiersz z `cofa_id`, a wiersz cofany zostaje.
CREATE TABLE inwestycja_zwolniona (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  podstawa TEXT NOT NULL CHECK (podstawa IN ('sse','psi')),
  numer TEXT NOT NULL CHECK (trim(numer) <> ''),
  dzien_wszczecia TEXT NOT NULL CHECK (date(dzien_wszczecia) IS dzien_wszczecia),
  dzien_wydania TEXT NOT NULL CHECK (date(dzien_wydania) IS dzien_wydania),
  dzien_konca TEXT NOT NULL CHECK (date(dzien_konca) IS dzien_konca),
  rodzaj_pomocy TEXT NOT NULL CHECK (rodzaj_pomocy IN ('inwestycja','praca')),
  dzien_startu_pomocy TEXT CHECK (dzien_startu_pomocy IS NULL OR date(dzien_startu_pomocy) IS dzien_startu_pomocy),  -- NULL = decyzja wydana przed 2027 albo zezwolenie
  max_pomoc_gr INTEGER NOT NULL CHECK (max_pomoc_gr >= 0),
  wycofano TEXT,                                         -- NULL = czynna, chwila UTC wycofania
  utworzono TEXT NOT NULL,
  CHECK (dzien_wszczecia <= dzien_wydania AND dzien_wydania <= dzien_konca)) STRICT;

-- Kwoty całej firmy za miesiąc, które są też w KPiR albo księgach. Kwoty zawarte w innej nie wchodzą do sumy.
CREATE TABLE inwestycja_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  inwestycja_id INTEGER NOT NULL REFERENCES inwestycja_zwolniona (id),
  miesiac TEXT NOT NULL CHECK (date(miesiac || '-01') IS miesiac || '-01'),
  w_tym_przychod_gr INTEGER NOT NULL CHECK (w_tym_przychod_gr >= 0),
  w_tym_koszty_gr INTEGER NOT NULL CHECK (w_tym_koszty_gr >= 0),
  w_tym_podatek_zwolniony_gr INTEGER NOT NULL CHECK (w_tym_podatek_zwolniony_gr >= 0),
  na_terenie_z_decyzji INTEGER NOT NULL CHECK (na_terenie_z_decyzji IN (0,1)),
  obejscie_prawa INTEGER NOT NULL CHECK (obejscie_prawa IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES inwestycja_kwota (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- Pomoc pozostała na 1 stycznia dla całej firmy, według roku.
CREATE TABLE inwestycja_pomoc (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  inwestycja_id INTEGER NOT NULL REFERENCES inwestycja_zwolniona (id),
  rok INTEGER NOT NULL CHECK (rok >= 2000),
  pozostalo_na_poczatek_gr INTEGER NOT NULL CHECK (pozostalo_na_poczatek_gr >= 0),
  cofa_id INTEGER UNIQUE REFERENCES inwestycja_pomoc (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- Utrata zwolnienia. Zapisuje ją N02-4-9; tu tylko tabela i jej reguły.
CREATE TABLE inwestycja_utrata (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  inwestycja_id INTEGER NOT NULL REFERENCES inwestycja_zwolniona (id),
  osoba_id INTEGER REFERENCES osoba (id),               -- NULL = firma jednoosobowa, bez wspólnika
  dzien_utraty TEXT NOT NULL CHECK (date(dzien_utraty) IS dzien_utraty),
  wplaty_kwartalne INTEGER NOT NULL CHECK (wplaty_kwartalne IN (0,1)),
  jedna_decyzja_albo_osobne_ksiegi INTEGER NOT NULL CHECK (jedna_decyzja_albo_osobne_ksiegi IN (0,1)),
  podatek_niezaplacony_gr INTEGER NOT NULL CHECK (podatek_niezaplacony_gr >= 0),
  cofa_id INTEGER UNIQUE REFERENCES inwestycja_utrata (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- wyzwalacze inwestycja_zwolniona
CREATE TRIGGER trg_inwestycja_zwolniona_usun BEFORE DELETE ON inwestycja_zwolniona
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;

-- wyzwalacze inwestycja_kwota
CREATE TRIGGER trg_inwestycja_kwota_zmiana BEFORE UPDATE ON inwestycja_kwota
WHEN NEW.id IS NOT OLD.id OR NEW.inwestycja_id IS NOT OLD.inwestycja_id OR NEW.miesiac IS NOT OLD.miesiac OR NEW.w_tym_przychod_gr IS NOT OLD.w_tym_przychod_gr OR NEW.w_tym_koszty_gr IS NOT OLD.w_tym_koszty_gr OR NEW.w_tym_podatek_zwolniony_gr IS NOT OLD.w_tym_podatek_zwolniony_gr OR NEW.na_terenie_z_decyzji IS NOT OLD.na_terenie_z_decyzji OR NEW.obejscie_prawa IS NOT OLD.obejscie_prawa OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_kwota_usun BEFORE DELETE ON inwestycja_kwota
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_inwestycja_kwota_podmiana_wstaw BEFORE INSERT ON inwestycja_kwota
WHEN EXISTS (SELECT 1 FROM inwestycja_kwota p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_kwota_podmiana_zmiana BEFORE UPDATE ON inwestycja_kwota
WHEN EXISTS (SELECT 1 FROM inwestycja_kwota p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_kwota_cofa BEFORE INSERT ON inwestycja_kwota
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM inwestycja_kwota o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_inwestycja_kwota_czynny BEFORE INSERT ON inwestycja_kwota
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM inwestycja_kwota s WHERE s.inwestycja_id IS NEW.inwestycja_id AND s.miesiac IS NEW.miesiac AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM inwestycja_kwota c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- wyzwalacze inwestycja_pomoc
CREATE TRIGGER trg_inwestycja_pomoc_zmiana BEFORE UPDATE ON inwestycja_pomoc
WHEN NEW.id IS NOT OLD.id OR NEW.inwestycja_id IS NOT OLD.inwestycja_id OR NEW.rok IS NOT OLD.rok OR NEW.pozostalo_na_poczatek_gr IS NOT OLD.pozostalo_na_poczatek_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_pomoc_usun BEFORE DELETE ON inwestycja_pomoc
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_inwestycja_pomoc_podmiana_wstaw BEFORE INSERT ON inwestycja_pomoc
WHEN EXISTS (SELECT 1 FROM inwestycja_pomoc p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_pomoc_podmiana_zmiana BEFORE UPDATE ON inwestycja_pomoc
WHEN EXISTS (SELECT 1 FROM inwestycja_pomoc p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_pomoc_cofa BEFORE INSERT ON inwestycja_pomoc
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM inwestycja_pomoc o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_inwestycja_pomoc_czynny BEFORE INSERT ON inwestycja_pomoc
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM inwestycja_pomoc s WHERE s.inwestycja_id IS NEW.inwestycja_id AND s.rok IS NEW.rok AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM inwestycja_pomoc c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- wyzwalacze inwestycja_utrata
CREATE TRIGGER trg_inwestycja_utrata_zmiana BEFORE UPDATE ON inwestycja_utrata
WHEN NEW.id IS NOT OLD.id OR NEW.inwestycja_id IS NOT OLD.inwestycja_id OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.dzien_utraty IS NOT OLD.dzien_utraty OR NEW.wplaty_kwartalne IS NOT OLD.wplaty_kwartalne OR NEW.jedna_decyzja_albo_osobne_ksiegi IS NOT OLD.jedna_decyzja_albo_osobne_ksiegi OR NEW.podatek_niezaplacony_gr IS NOT OLD.podatek_niezaplacony_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_utrata_usun BEFORE DELETE ON inwestycja_utrata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_inwestycja_utrata_podmiana_wstaw BEFORE INSERT ON inwestycja_utrata
WHEN EXISTS (SELECT 1 FROM inwestycja_utrata p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_utrata_podmiana_zmiana BEFORE UPDATE ON inwestycja_utrata
WHEN EXISTS (SELECT 1 FROM inwestycja_utrata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_inwestycja_utrata_cofa BEFORE INSERT ON inwestycja_utrata
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM inwestycja_utrata o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_inwestycja_utrata_czynny BEFORE INSERT ON inwestycja_utrata
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM inwestycja_utrata s WHERE s.inwestycja_id IS NEW.inwestycja_id AND s.osoba_id IS NEW.osoba_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM inwestycja_utrata c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
