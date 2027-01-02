-- Decyzje organu o ratach albo rozłożeniu (art. 67a i 49 OP). Kartoteka decyzji: jedna czynna na zobowiązanie, okres i osobę.
CREATE TABLE decyzja_organu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zobowiazanie TEXT NOT NULL CHECK (zobowiazanie IN ('vat','zaliczka-pit','doplata-zeznania','zaliczka-cit','cit-roczny',
    'skladka-zdrowotna','zus-dra','ryczalt','ryczalt-roczny','pit4','pcc','cit-ryczalt','cit-budynki','cit-exit','cit-zrodlo','cit-wyplaty')),
  okres TEXT NOT NULL CHECK (length(okres) IN (4,7)),
  osoba_id INTEGER REFERENCES osoba (id),        -- NULL = firma albo właściciel JDG
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('podatek','zaleglosc','skladka')),
  wniosek TEXT CHECK (wniosek IS NULL OR date(wniosek) IS wniosek),
  data_decyzji TEXT NOT NULL CHECK (date(data_decyzji) IS data_decyzji),
  doreczono TEXT CHECK (doreczono IS NULL OR date(doreczono) IS doreczono),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  oplata_prolongacyjna_gr INTEGER CHECK (oplata_prolongacyjna_gr >= 0),
  termin_pierwotny TEXT CHECK (termin_pierwotny IS NULL OR date(termin_pierwotny) IS termin_pierwotny),  -- NULL tylko po przeniesieniu
  uwagi TEXT, wycofano TEXT, powod_wycofania TEXT, utworzono TEXT NOT NULL,
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_decyzja_organu_czynna ON decyzja_organu (zobowiazanie, okres, COALESCE(osoba_id, 0)) WHERE wycofano IS NULL;

-- Rata decyzji albo podatku lokalnego. Cofnięcie dopisuje wiersz z `cofa_id`, a pierwotna rata zostaje.
CREATE TABLE rata (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  decyzja_organu_id INTEGER REFERENCES decyzja_organu (id), podatek_lokalny_id INTEGER REFERENCES podatek_lokalny (id),
  nr INTEGER NOT NULL CHECK (nr > 0),
  termin_podany TEXT NOT NULL CHECK (date(termin_podany) IS termin_podany), termin TEXT NOT NULL CHECK (date(termin) IS termin),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  w_tym_odsetki_gr INTEGER CHECK (w_tym_odsetki_gr IS NULL OR w_tym_odsetki_gr BETWEEN 0 AND kwota_gr),   -- NULL tylko po przeniesieniu
  utworzono TEXT NOT NULL,
  cofa_id INTEGER UNIQUE REFERENCES rata (id), powod_cofniecia TEXT,
  CHECK ((decyzja_organu_id IS NULL) <> (podatek_lokalny_id IS NULL)), CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- Wpłata raty decyzji. Storno i poprawka dopisują wiersz, a pierwotny zapis zostaje.
CREATE TABLE decyzja_organu_wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rata_id INTEGER NOT NULL REFERENCES rata (id),
  data TEXT NOT NULL CHECK (date(data) IS data), kwota_gr INTEGER NOT NULL, utworzono TEXT NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES decyzja_organu_wplata (id), powod_korekty TEXT,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)), CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;

-- Wyzwalacze z generatora wzorców bazy, po jednym zestawie na tabelę.
-- decyzja_organu
CREATE TRIGGER trg_decyzja_organu_usun BEFORE DELETE ON decyzja_organu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
-- rata
CREATE TRIGGER trg_rata_dopinane_w_tym_odsetki_gr BEFORE UPDATE OF w_tym_odsetki_gr ON rata
WHEN OLD.w_tym_odsetki_gr IS NOT NULL AND NEW.w_tym_odsetki_gr IS NOT OLD.w_tym_odsetki_gr
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_rata_zmiana BEFORE UPDATE ON rata
WHEN NEW.id IS NOT OLD.id OR NEW.decyzja_organu_id IS NOT OLD.decyzja_organu_id OR NEW.podatek_lokalny_id IS NOT OLD.podatek_lokalny_id OR NEW.nr IS NOT OLD.nr OR NEW.termin_podany IS NOT OLD.termin_podany OR NEW.termin IS NOT OLD.termin OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.utworzono IS NOT OLD.utworzono OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rata_usun BEFORE DELETE ON rata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_rata_podmiana_wstaw BEFORE INSERT ON rata
WHEN EXISTS (SELECT 1 FROM rata p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rata_podmiana_zmiana BEFORE UPDATE ON rata
WHEN EXISTS (SELECT 1 FROM rata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rata_cofa BEFORE INSERT ON rata
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM rata o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_rata_czynny BEFORE INSERT ON rata
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM rata s WHERE s.decyzja_organu_id IS NEW.decyzja_organu_id AND s.podatek_lokalny_id IS NEW.podatek_lokalny_id AND s.nr IS NEW.nr AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM rata c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
-- decyzja_organu_wplata
CREATE TRIGGER trg_decyzja_organu_wplata_zmiana BEFORE UPDATE ON decyzja_organu_wplata
WHEN NEW.id IS NOT OLD.id OR NEW.rata_id IS NOT OLD.rata_id OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.utworzono IS NOT OLD.utworzono OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_usun BEFORE DELETE ON decyzja_organu_wplata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_storno BEFORE INSERT ON decyzja_organu_wplata
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM decyzja_organu_wplata o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_podmiana_wstaw BEFORE INSERT ON decyzja_organu_wplata
WHEN EXISTS (SELECT 1 FROM decyzja_organu_wplata p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_decyzja_organu_wplata_podmiana_zmiana BEFORE UPDATE ON decyzja_organu_wplata
WHEN EXISTS (SELECT 1 FROM decyzja_organu_wplata p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
