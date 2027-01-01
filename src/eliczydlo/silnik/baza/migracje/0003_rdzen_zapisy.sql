-- przebudowa
-- Osoba dostaje rolę wspólnika i dane do ewidencji. Zmiana CHECK roli wymaga przebudowy tabeli.
CREATE TABLE osoba_nowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, imie TEXT NOT NULL CHECK (trim(imie) <> ''), nazwisko TEXT NOT NULL CHECK (trim(nazwisko) <> ''),
  pesel TEXT UNIQUE CHECK (length(pesel) = 11 AND pesel NOT GLOB '*[^0-9]*'),  -- NULL = nie podano, np. cudzoziemiec bez PESEL
  rola TEXT NOT NULL CHECK (rola IN ('wlasciciel','osoba_wspolpracujaca','pracownik','wspolnik')),
  adres_wojewodztwo TEXT, adres_powiat TEXT, adres_gmina TEXT, adres_miejscowosc TEXT, adres_ulica TEXT, adres_nr_domu TEXT,
  adres_nr_lokalu TEXT, adres_kod_pocztowy TEXT, kod_urzedu_skarbowego TEXT, nazwisko_rodowe TEXT, obywatelstwo TEXT,
  kod_zawodu TEXT, kod_oddzialu_nfz_dawny TEXT, kod_oddzialu_nfz TEXT,
  zameldowanie_kod TEXT, zameldowanie_miejscowosc TEXT, zameldowanie_gmina TEXT, zameldowanie_ulica TEXT,
  zameldowanie_dom TEXT, zameldowanie_lokal TEXT, zameldowanie_telefon TEXT,
  zamieszkanie_kod TEXT, zamieszkanie_miejscowosc TEXT, zamieszkanie_gmina TEXT, zamieszkanie_ulica TEXT,
  zamieszkanie_dom TEXT, zamieszkanie_lokal TEXT, zamieszkanie_telefon TEXT,
  korespondencja_kod TEXT, korespondencja_miejscowosc TEXT, korespondencja_ulica TEXT, korespondencja_dom TEXT,
  korespondencja_lokal TEXT, korespondencja_telefon TEXT,
  kraj_zamieszkania TEXT,                          -- dwie litery, pilnuje usługa; NULL = nie podano, nie Polska
  adres_zagraniczny_miejscowosc TEXT, adres_zagraniczny_kod TEXT, adres_zagraniczny_ulica TEXT,  -- w kraju z kraj_zamieszkania
  adres_zagraniczny_numer TEXT, nr_zagraniczny TEXT, kraj_wydania_numeru TEXT,
  nip TEXT CHECK (nip IS NULL OR (length(nip) = 10 AND nip NOT GLOB '*[^0-9]*')),  -- NULL = nie podano
  data_urodzenia TEXT CHECK (data_urodzenia IS NULL OR date(data_urodzenia) IS data_urodzenia),  -- NULL = nie podano
  kobieta INTEGER CHECK (kobieta IN (0,1)),        -- NULL = nie podano
  wycofano TEXT, utworzono TEXT NOT NULL,
  CHECK (rola <> 'pracownik' OR pesel IS NOT NULL)) STRICT;
INSERT INTO osoba_nowa (id, imie, nazwisko, pesel, rola, adres_wojewodztwo, adres_powiat, adres_gmina, adres_miejscowosc,
  adres_ulica, adres_nr_domu, adres_nr_lokalu, adres_kod_pocztowy, kod_urzedu_skarbowego, nazwisko_rodowe, obywatelstwo,
  kod_zawodu, kod_oddzialu_nfz_dawny, kod_oddzialu_nfz, zameldowanie_kod, zameldowanie_miejscowosc, zameldowanie_gmina,
  zameldowanie_ulica, zameldowanie_dom, zameldowanie_lokal, zameldowanie_telefon, zamieszkanie_kod, zamieszkanie_miejscowosc,
  zamieszkanie_gmina, zamieszkanie_ulica, zamieszkanie_dom, zamieszkanie_lokal, zamieszkanie_telefon, korespondencja_kod,
  korespondencja_miejscowosc, korespondencja_ulica, korespondencja_dom, korespondencja_lokal, korespondencja_telefon,
  kraj_zamieszkania, adres_zagraniczny_miejscowosc, adres_zagraniczny_kod, adres_zagraniczny_ulica, adres_zagraniczny_numer,
  nr_zagraniczny, kraj_wydania_numeru, wycofano, utworzono)
SELECT id, imie, nazwisko, pesel, rola, adres_wojewodztwo, adres_powiat, adres_gmina, adres_miejscowosc,
  adres_ulica, adres_nr_domu, adres_nr_lokalu, adres_kod_pocztowy, kod_urzedu_skarbowego, nazwisko_rodowe, obywatelstwo,
  kod_zawodu, kod_oddzialu_nfz_dawny, kod_oddzialu_nfz, zameldowanie_kod, zameldowanie_miejscowosc, zameldowanie_gmina,
  zameldowanie_ulica, zameldowanie_dom, zameldowanie_lokal, zameldowanie_telefon, zamieszkanie_kod, zamieszkanie_miejscowosc,
  zamieszkanie_gmina, zamieszkanie_ulica, zamieszkanie_dom, zamieszkanie_lokal, zamieszkanie_telefon, korespondencja_kod,
  korespondencja_miejscowosc, korespondencja_ulica, korespondencja_dom, korespondencja_lokal, korespondencja_telefon,
  kraj_zamieszkania, adres_zagraniczny_miejscowosc, adres_zagraniczny_kod, adres_zagraniczny_ulica, adres_zagraniczny_numer,
  nr_zagraniczny, kraj_wydania_numeru, wycofano, utworzono
FROM osoba;
DROP TABLE osoba;
ALTER TABLE osoba_nowa RENAME TO osoba;

-- Zdarzenie podmiotu dostaje pięć rodzajów likwidacji, upadłości i przekształcenia. Zmiana CHECK wymaga przebudowy.
CREATE TABLE zdarzenie_podmiotu_nowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wpis_krs','zbycie_udzialow','zmiana_krs','umowa_spolki','uchwala_zatwierdzenia','wykreslenie',
    'otwarcie_likwidacji','ogloszenie_likwidacji','zatwierdzenie_likwidacji','ogloszenie_upadlosci','przeksztalcenie')),
  data TEXT NOT NULL CHECK (date(data) IS data),
  forma TEXT CHECK (forma IN ('s24','notarialna')),          -- forma umowy; NULL = nie podano
  kapital_gr INTEGER, udzial_gr INTEGER, oplaty_gr INTEGER,  -- NULL = nie podano; minima są w danych FC
  bilans TEXT CHECK (bilans IS NULL OR date(bilans) IS bilans), -- dzień bilansowy uchwały; NULL = nie podano
  cofa_id INTEGER UNIQUE REFERENCES zdarzenie_podmiotu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (rodzaj <> 'umowa_spolki' OR (forma IS NOT NULL AND kapital_gr IS NOT NULL AND udzial_gr IS NOT NULL)),
  CHECK (rodzaj <> 'umowa_spolki' OR forma IS NOT 's24' OR oplaty_gr IS NOT NULL),
  CHECK (rodzaj <> 'uchwala_zatwierdzenia' OR bilans IS NOT NULL),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
INSERT INTO zdarzenie_podmiotu_nowa (id, rodzaj, data, forma, kapital_gr, udzial_gr, oplaty_gr, bilans, cofa_id, powod_cofniecia, utworzono)
SELECT id, rodzaj, data, forma, kapital_gr, udzial_gr, oplaty_gr, bilans, cofa_id, powod_cofniecia, utworzono
FROM zdarzenie_podmiotu;
DROP TABLE zdarzenie_podmiotu;
ALTER TABLE zdarzenie_podmiotu_nowa RENAME TO zdarzenie_podmiotu;

-- Wspólnik, wpłata i złożenie wskazują osobę. NULL znaczy, że danych osoby nie podano (firma, udział bez osoby).
ALTER TABLE wspolnik ADD COLUMN osoba_id INTEGER REFERENCES osoba (id);
ALTER TABLE wplata ADD COLUMN osoba_id INTEGER REFERENCES osoba (id);
ALTER TABLE zlozenie ADD COLUMN osoba_id INTEGER REFERENCES osoba (id);

-- Okres zawieszenia dostaje dane wniosku i wznowienia. Każda kolumna NULL = nie podano.
ALTER TABLE okres_zawieszenia ADD COLUMN dzien_wniosku TEXT CHECK (dzien_wniosku IS NULL OR date(dzien_wniosku) IS dzien_wniosku);
ALTER TABLE okres_zawieszenia ADD COLUMN dzien_wniosku_wznowienia TEXT CHECK (dzien_wniosku_wznowienia IS NULL OR date(dzien_wniosku_wznowienia) IS dzien_wniosku_wznowienia);
ALTER TABLE okres_zawieszenia ADD COLUMN zatrudnienie TEXT CHECK (zatrudnienie IN ('brak','tylko_na_urlopach'));
ALTER TABLE okres_zawieszenia ADD COLUMN wszyscy_wspolnicy INTEGER CHECK (wszyscy_wspolnicy IN (0,1));
ALTER TABLE okres_zawieszenia ADD COLUMN przychody_kasowo INTEGER CHECK (przychody_kasowo IN (0,1));

-- Podatek lokalny wpisany osobno dla każdej gminy. NULL gminy = wiersz przeniesiony ze starego programu.
CREATE TABLE podatek_lokalny (
  id INTEGER PRIMARY KEY AUTOINCREMENT, podatek TEXT NOT NULL CHECK (podatek IN ('nieruchomosci','srodki_transportowe')),
  rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100), dokument TEXT NOT NULL CHECK (dokument IN ('decyzja','deklaracja')),
  gmina TEXT, kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0), wycofano TEXT, utworzono TEXT NOT NULL) STRICT;

-- Wyzwalacze tabel zmienionych w tej migracji: wynik wyzwalacze() z klasy każdej tabeli.
-- osoba
CREATE TRIGGER trg_osoba_usun BEFORE DELETE ON osoba
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
-- wspolnik
CREATE TRIGGER trg_wspolnik_usun BEFORE DELETE ON wspolnik
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wspolnik_zamkniety BEFORE INSERT ON wspolnik
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir', 'ryczalt') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_wspolnik_okno_wstaw BEFORE INSERT ON wspolnik
WHEN EXISTS (SELECT 1 FROM wspolnik p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.nazwa IS NEW.nazwa AND p.osoba_id IS NEW.osoba_id)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_wspolnik_okno_zmiana BEFORE UPDATE ON wspolnik
WHEN EXISTS (SELECT 1 FROM wspolnik p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.nazwa IS NEW.nazwa AND p.osoba_id IS NEW.osoba_id)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
-- wplata
CREATE TRIGGER trg_wplata_dopinane_dokument_id BEFORE UPDATE OF dokument_id ON wplata
WHEN OLD.dokument_id IS NOT NULL AND NEW.dokument_id IS NOT OLD.dokument_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_zmiana BEFORE UPDATE ON wplata
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.okres IS NOT OLD.okres OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.uwagi IS NOT OLD.uwagi OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.osoba_id IS NOT OLD.osoba_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_usun BEFORE DELETE ON wplata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wplata_storno BEFORE INSERT ON wplata
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM wplata o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_wplata_podmiana_wstaw BEFORE INSERT ON wplata
WHEN EXISTS (SELECT 1 FROM wplata p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_podmiana_zmiana BEFORE UPDATE ON wplata
WHEN EXISTS (SELECT 1 FROM wplata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- zlozenie
CREATE TRIGGER trg_zlozenie_zmiana BEFORE UPDATE ON zlozenie
WHEN NEW.id IS NOT OLD.id OR NEW.kanal IS NOT OLD.kanal OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.okres IS NOT OLD.okres OR NEW.identyfikator IS NOT OLD.identyfikator OR NEW.numer_dokumentu IS NOT OLD.numer_dokumentu OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.zlozono IS NOT OLD.zlozono OR NEW.status IS NOT OLD.status OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.deklaracja_id IS NOT OLD.deklaracja_id OR NEW.sciezka_potwierdzenia IS NOT OLD.sciezka_potwierdzenia OR NEW.sha256_pliku IS NOT OLD.sha256_pliku OR NEW.uwagi IS NOT OLD.uwagi OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono OR NEW.osoba_id IS NOT OLD.osoba_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zlozenie_usun BEFORE DELETE ON zlozenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zlozenie_podmiana_wstaw BEFORE INSERT ON zlozenie
WHEN EXISTS (SELECT 1 FROM zlozenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zlozenie_podmiana_zmiana BEFORE UPDATE ON zlozenie
WHEN EXISTS (SELECT 1 FROM zlozenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zlozenie_cofa BEFORE INSERT ON zlozenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zlozenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
-- okres_zawieszenia
CREATE TRIGGER trg_okres_zawieszenia_usun BEFORE DELETE ON okres_zawieszenia
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
-- zdarzenie_podmiotu
CREATE TRIGGER trg_zdarzenie_podmiotu_zmiana BEFORE UPDATE ON zdarzenie_podmiotu
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.forma IS NOT OLD.forma OR NEW.kapital_gr IS NOT OLD.kapital_gr OR NEW.udzial_gr IS NOT OLD.udzial_gr OR NEW.oplaty_gr IS NOT OLD.oplaty_gr OR NEW.bilans IS NOT OLD.bilans OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_usun BEFORE DELETE ON zdarzenie_podmiotu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_podmiana_wstaw BEFORE INSERT ON zdarzenie_podmiotu
WHEN EXISTS (SELECT 1 FROM zdarzenie_podmiotu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_podmiana_zmiana BEFORE UPDATE ON zdarzenie_podmiotu
WHEN EXISTS (SELECT 1 FROM zdarzenie_podmiotu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_cofa BEFORE INSERT ON zdarzenie_podmiotu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zdarzenie_podmiotu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
-- podatek_lokalny
CREATE TRIGGER trg_podatek_lokalny_usun BEFORE DELETE ON podatek_lokalny
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
