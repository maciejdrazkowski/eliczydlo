CREATE TABLE okres_ubezpieczenia (
  id INTEGER PRIMARY KEY AUTOINCREMENT, osoba_id INTEGER NOT NULL REFERENCES osoba (id),
  kod_tytulu TEXT NOT NULL CHECK (length(kod_tytulu) = 4 AND kod_tytulu NOT GLOB '*[^0-9]*'),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  zgloszono TEXT CHECK (zgloszono IS NULL OR date(zgloszono) IS zgloszono), -- NULL = wiersz przeniesiony bez tego dnia
  podstawa_zdrowotnej TEXT NOT NULL CHECK (podstawa_zdrowotnej IN ('dochod','przychod','ryczalt')),
  podstawa_deklarowana_gr INTEGER,             -- NULL = najniższa
  wspolpracuje_z_osoba_id INTEGER REFERENCES osoba (id) CHECK (wspolpracuje_z_osoba_id <> osoba_id), -- tylko osoba współpracująca: właściciel albo wspólnik
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE TABLE ulga_skladkowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_ubezpieczenia_id INTEGER NOT NULL REFERENCES okres_ubezpieczenia (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ulga_na_start','preferencyjne_skladki','maly_zus_plus')),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  podstawa_prawna TEXT NOT NULL CHECK (trim(podstawa_prawna) <> ''),
  liczona_od TEXT CHECK (liczona_od IS NULL OR (date(liczona_od) IS liczona_od AND liczona_od <= od)), -- dzień rozpoczęcia działalności; NULL = od
  pierwsza_dzialalnosc INTEGER CHECK (pierwsza_dzialalnosc IN (0,1)),   -- NULL = brak odpowiedzi
  koniec_poprzedniej TEXT CHECK (koniec_poprzedniej IS NULL OR date(koniec_poprzedniej) IS koniec_poprzedniej),
  byly_pracodawca INTEGER CHECK (byly_pracodawca IN (0,1)),             -- NULL = brak odpowiedzi
  rolnik_art_5a INTEGER CHECK (rolnik_art_5a IN (0,1)),                 -- NULL = brak odpowiedzi
  wycofano TEXT, utworzono TEXT NOT NULL,
  CHECK (pierwsza_dzialalnosc IS NOT 1 OR koniec_poprzedniej IS NULL)) STRICT;
CREATE TABLE okres_wspolnika (
  id INTEGER PRIMARY KEY AUTOINCREMENT, osoba_id INTEGER NOT NULL REFERENCES osoba (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('jednoosobowa_zoo','spolka_osobowa')),
  kod_tytulu TEXT CHECK (kod_tytulu IS NULL OR (length(kod_tytulu) = 4 AND kod_tytulu NOT GLOB '*[^0-9]*')), -- NULL = nie podano
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  zgloszono TEXT CHECK (zgloszono IS NULL OR date(zgloszono) IS zgloszono),
  chorobowa INTEGER CHECK (chorobowa IN (0,1)),       -- NULL = brak odpowiedzi
  wniosek_er INTEGER CHECK (wniosek_er IN (0,1)),     -- dobrowolne E i R przy zbiegu; NULL = brak odpowiedzi
  podstawa_deklarowana_gr INTEGER,                    -- NULL = najniższa
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE TABLE okres_wspolnika_chorobowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_wspolnika_id INTEGER NOT NULL REFERENCES okres_wspolnika (id),
  od TEXT NOT NULL CHECK (date(od) IS od AND substr(od, 9, 2) = '01'), chorobowa INTEGER NOT NULL CHECK (chorobowa IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES okres_wspolnika_chorobowa (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE okres_wspolnika_tytul (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_wspolnika_id INTEGER NOT NULL REFERENCES okres_wspolnika (id),
  od TEXT NOT NULL CHECK (date(od) IS od AND substr(od, 9, 2) = '01'), tytul TEXT NOT NULL CHECK (tytul IN ('jdg','wspolnik')),
  cofa_id INTEGER UNIQUE REFERENCES okres_wspolnika_tytul (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE podstawa_etatu (                  -- od = pierwszy, do = ostatni dzień miesiąca
  id INTEGER PRIMARY KEY AUTOINCREMENT, osoba_id INTEGER NOT NULL REFERENCES osoba (id),
  od TEXT NOT NULL CHECK (date(od) IS od AND substr(od, 9, 2) = '01'),
  "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od AND substr(date("do", '+1 day'), 9, 2) = '01')),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr >= 0), wycofano TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE TABLE skladka_reczna (
  id INTEGER PRIMARY KEY AUTOINCREMENT, osoba_id INTEGER REFERENCES osoba (id), wspolnik_id INTEGER REFERENCES wspolnik (id),
  miesiac TEXT NOT NULL CHECK (date(miesiac || '-01') IS miesiac || '-01'),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('spoleczne','zdrowotna')), kwota_gr INTEGER NOT NULL CHECK (kwota_gr >= 0),
  cofa_id INTEGER UNIQUE REFERENCES skladka_reczna (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((osoba_id IS NULL) <> (wspolnik_id IS NULL)), CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
ALTER TABLE zakres_skladek ADD COLUMN okres_ubezpieczenia_id INTEGER REFERENCES okres_ubezpieczenia (id);
CREATE UNIQUE INDEX uq_zakres_okres ON zakres_skladek (okres_ubezpieczenia_id, skladka) WHERE wycofano IS NULL;
CREATE TRIGGER trg_okres_ubezpieczenia_usun BEFORE DELETE ON okres_ubezpieczenia
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ulga_skladkowa_usun BEFORE DELETE ON ulga_skladkowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_okres_wspolnika_usun BEFORE DELETE ON okres_wspolnika
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_okres_wspolnika_chorobowa_zmiana BEFORE UPDATE ON okres_wspolnika_chorobowa
WHEN NEW.id IS NOT OLD.id OR NEW.okres_wspolnika_id IS NOT OLD.okres_wspolnika_id OR NEW.od IS NOT OLD.od OR NEW.chorobowa IS NOT OLD.chorobowa OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_chorobowa_usun BEFORE DELETE ON okres_wspolnika_chorobowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_okres_wspolnika_chorobowa_podmiana_wstaw BEFORE INSERT ON okres_wspolnika_chorobowa
WHEN EXISTS (SELECT 1 FROM okres_wspolnika_chorobowa p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_chorobowa_podmiana_zmiana BEFORE UPDATE ON okres_wspolnika_chorobowa
WHEN EXISTS (SELECT 1 FROM okres_wspolnika_chorobowa p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_chorobowa_cofa BEFORE INSERT ON okres_wspolnika_chorobowa
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM okres_wspolnika_chorobowa o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_okres_wspolnika_chorobowa_czynny BEFORE INSERT ON okres_wspolnika_chorobowa
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM okres_wspolnika_chorobowa s WHERE s.okres_wspolnika_id IS NEW.okres_wspolnika_id AND s.od IS NEW.od AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM okres_wspolnika_chorobowa c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_okres_wspolnika_tytul_zmiana BEFORE UPDATE ON okres_wspolnika_tytul
WHEN NEW.id IS NOT OLD.id OR NEW.okres_wspolnika_id IS NOT OLD.okres_wspolnika_id OR NEW.od IS NOT OLD.od OR NEW.tytul IS NOT OLD.tytul OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_tytul_usun BEFORE DELETE ON okres_wspolnika_tytul
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_okres_wspolnika_tytul_podmiana_wstaw BEFORE INSERT ON okres_wspolnika_tytul
WHEN EXISTS (SELECT 1 FROM okres_wspolnika_tytul p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_tytul_podmiana_zmiana BEFORE UPDATE ON okres_wspolnika_tytul
WHEN EXISTS (SELECT 1 FROM okres_wspolnika_tytul p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_tytul_cofa BEFORE INSERT ON okres_wspolnika_tytul
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM okres_wspolnika_tytul o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_okres_wspolnika_tytul_czynny BEFORE INSERT ON okres_wspolnika_tytul
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM okres_wspolnika_tytul s WHERE s.okres_wspolnika_id IS NEW.okres_wspolnika_id AND s.od IS NEW.od AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM okres_wspolnika_tytul c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_podstawa_etatu_usun BEFORE DELETE ON podstawa_etatu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_skladka_reczna_zmiana BEFORE UPDATE ON skladka_reczna
WHEN NEW.id IS NOT OLD.id OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.wspolnik_id IS NOT OLD.wspolnik_id OR NEW.miesiac IS NOT OLD.miesiac OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_skladka_reczna_usun BEFORE DELETE ON skladka_reczna
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_skladka_reczna_podmiana_wstaw BEFORE INSERT ON skladka_reczna
WHEN EXISTS (SELECT 1 FROM skladka_reczna p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_skladka_reczna_podmiana_zmiana BEFORE UPDATE ON skladka_reczna
WHEN EXISTS (SELECT 1 FROM skladka_reczna p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_skladka_reczna_cofa BEFORE INSERT ON skladka_reczna
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM skladka_reczna o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_skladka_reczna_czynny BEFORE INSERT ON skladka_reczna
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM skladka_reczna s WHERE s.osoba_id IS NEW.osoba_id AND s.wspolnik_id IS NEW.wspolnik_id AND s.miesiac IS NEW.miesiac AND s.rodzaj IS NEW.rodzaj AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM skladka_reczna c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
