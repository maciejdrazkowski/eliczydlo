-- Przyspieszona amortyzacja i wydatki na samochód w KPiR: metody, wpłaty na środek, wykreślenie,
-- kartoteka samochodu, wydatki i przebieg pojazdu. Kwoty są w groszach, stawki tekstem z kropką,
-- tak/nie jako 0 albo 1. Wyzwalacze są wynikiem wyzwalacze() z opisów w klasy.py.

-- Metoda środka po pierwszym odpisie: liniowa albo degresywna, z rokiem przejścia i częścią wcześniejszych odpisów.
-- NULL w metoda_dalsza znaczy, że metoda nie jest jednorazowa, i wtedy trzy ostatnie kolumny są puste.
CREATE TABLE srodek_trwaly_metoda (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  gmina_z_wykazu INTEGER NOT NULL CHECK (gmina_z_wykazu IN (0,1)),
  gmina_do_roku INTEGER,                   -- ostatni rok współczynnika 3,0; NULL = bez końca
  metoda_dalsza TEXT CHECK (metoda_dalsza IN ('liniowa','degresywna')),   -- NULL = metoda nie jest jednorazowa
  liniowa_od INTEGER,                      -- rok przejścia na liniową; NULL = nadal degresywna
  odpisy_przed_w_roku_gr INTEGER,          -- część wcześniejszych odpisów z roku dnia odpisy_przed_do; NULL = nie podano
  miesiac_jednorazowego TEXT CHECK (date(miesiac_jednorazowego || '-01') IS miesiac_jednorazowego || '-01'),
  kwota_jednorazowa_gr INTEGER,
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),
  cofa_id INTEGER UNIQUE REFERENCES srodek_trwaly_metoda (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)),
  CHECK (metoda_dalsza IS NOT NULL OR (miesiac_jednorazowego IS NULL AND kwota_jednorazowa_gr IS NULL AND obliczenie_id IS NULL))
) STRICT;

-- Wpłata na środek trwały. Koszt to część wpłaty zaliczona do kosztów, a pozostała część zwiększa wartość środka.
CREATE TABLE srodek_wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data TEXT NOT NULL CHECK (date(data) IS data),
  opis TEXT,
  dostawca TEXT,
  numer_dowodu TEXT,
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),   -- NULL = wpłata bez faktury
  kwota_gr INTEGER NOT NULL,
  koszt_gr INTEGER NOT NULL,
  kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),             -- NULL = brak wpisu w KPiR
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES srodek_wplata (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_srodek_wplata_storno ON srodek_wplata (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Przypisanie wpłaty do środka. Wpłata może dotyczyć kilku środków tylko po kolejnych powiązaniach.
CREATE TABLE srodek_wplata_powiazanie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_wplata_id INTEGER NOT NULL REFERENCES srodek_wplata (id),
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  cofa_id INTEGER UNIQUE REFERENCES srodek_wplata_powiazanie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Cofnięcie wpłaty na środek, np. zwrot wpłaty. Jedno czynne cofnięcie na wpłatę.
CREATE TABLE srodek_wplata_cofniecie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_wplata_id INTEGER NOT NULL REFERENCES srodek_wplata (id),
  zdarzenie TEXT NOT NULL CHECK (trim(zdarzenie) <> ''),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  numer_dowodu TEXT,
  kwota_gr INTEGER NOT NULL,
  kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),             -- NULL = brak wpisu w KPiR
  cofa_id INTEGER UNIQUE REFERENCES srodek_wplata_cofniecie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Dane samochodu osobowego przy środku trwałym. Jeden wiersz na środek.
CREATE TABLE samochod_srodka (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL UNIQUE REFERENCES srodek_trwaly (id),
  dowod_emisji TEXT,
  ubezpieczony_dobrowolnie INTEGER CHECK (ubezpieczony_dobrowolnie IN (0,1)),          -- NULL = nie zapytano
  elektryczny_po_zgodzie_ke INTEGER CHECK (elektryczny_po_zgodzie_ke IN (0,1)),        -- NULL = nie zapytano
  odpisy_przed_w_kosztach_gr INTEGER,                                                   -- NULL = nie podano
  utworzono TEXT NOT NULL
) STRICT;

-- Wydatek na samochód. Część kwoty zaliczona do kosztów jest w koszt_gr, a korekta idzie osobnym wpisem.
CREATE TABLE samochod_wydatek (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pojazd_id INTEGER NOT NULL,              -- numer z vat.usluga_pojazd; bez REFERENCES, bo tabela jest w innym module
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  data TEXT NOT NULL CHECK (date(data) IS data),
  rodzaj TEXT NOT NULL,
  wydatek_gr INTEGER,                      -- NULL = przeniesiony bez kwoty
  koszt_gr INTEGER NOT NULL,
  kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
  korekta_wpis_id INTEGER REFERENCES kpir_wpis (id),
  obliczenie_id INTEGER NOT NULL REFERENCES obliczenie_zapisane (id),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES samochod_wydatek (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_samochod_wydatek_storno ON samochod_wydatek (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Okres ewidencji przebiegu pojazdu. Nakładania okresów dla jednego pojazdu pilnuje wyzwalacz okna.
CREATE TABLE pojazd_ewidencja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pojazd_id INTEGER NOT NULL,              -- numer z vat.usluga_pojazd; bez REFERENCES, jak w samochod_wydatek
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK (date("do") IS "do" AND "do" >= od),   -- NULL = koniec nieznany
  utworzono TEXT NOT NULL
) STRICT;

-- Stan licznika: początek okresu, koniec okresu albo koniec używania pojazdu.
CREATE TABLE pojazd_licznik (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ewidencja_id INTEGER NOT NULL REFERENCES pojazd_ewidencja (id),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  stan_km INTEGER NOT NULL,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('poczatek','koniec_okresu','koniec')),
  cofa_id INTEGER UNIQUE REFERENCES pojazd_licznik (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Przejazd w ewidencji. Licznik wydania i zwrotu wskazują stan licznika, a zwykły przejazd ma je puste.
CREATE TABLE pojazd_przejazd (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ewidencja_id INTEGER NOT NULL REFERENCES pojazd_ewidencja (id),
  nr INTEGER NOT NULL,
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  cel TEXT,
  skad TEXT,
  dokad TEXT,
  km INTEGER NOT NULL,
  osoba TEXT,
  podatnik INTEGER NOT NULL CHECK (podatnik IN (0,1)),
  udostepnienie INTEGER NOT NULL CHECK (udostepnienie IN (0,1)),
  licznik_wydania INTEGER REFERENCES pojazd_licznik (id),
  licznik_zwrotu INTEGER REFERENCES pojazd_licznik (id),
  cofa_id INTEGER UNIQUE REFERENCES pojazd_przejazd (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Potwierdzenie ewidencji za okres, np. miesiąc RRRR-MM.
CREATE TABLE pojazd_potwierdzenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ewidencja_id INTEGER NOT NULL REFERENCES pojazd_ewidencja (id),
  okres TEXT NOT NULL CHECK (date(okres || '-01') IS okres || '-01'),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  cofa_id INTEGER UNIQUE REFERENCES pojazd_potwierdzenie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Wykreślenie środka z kartoteki: przychód z likwidacji, koszt albo wpis w KPiR. Jedno czynne wykreślenie na środek.
CREATE TABLE srodek_trwaly_wykreslenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  data TEXT NOT NULL CHECK (date(data) IS data),
  przyczyna TEXT NOT NULL CHECK (przyczyna IN ('S','X','K','D','N','I')),
  dokument TEXT,                           -- NULL = stary program nie zapisał dokumentu
  numer_ksef TEXT,                         -- NULL = brak numeru KSeF
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id),
  przychod_gr INTEGER NOT NULL,
  koszt_gr INTEGER NOT NULL,
  wpis_przychod_id INTEGER REFERENCES kpir_wpis (id),      -- NULL = bez wpisu
  wpis_koszt_id INTEGER REFERENCES kpir_wpis (id),         -- NULL = bez wpisu
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),   -- NULL = wykreślenie przeniesione
  cofa_id INTEGER UNIQUE REFERENCES srodek_trwaly_wykreslenie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Wyzwalacze srodek_trwaly_metoda.
CREATE TRIGGER trg_srodek_trwaly_metoda_dopinane_liniowa_od BEFORE UPDATE OF liniowa_od ON srodek_trwaly_metoda
WHEN OLD.liniowa_od IS NOT NULL AND NEW.liniowa_od IS NOT OLD.liniowa_od
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_dopinane_gmina_do_roku BEFORE UPDATE OF gmina_do_roku ON srodek_trwaly_metoda
WHEN OLD.gmina_do_roku IS NOT NULL AND NEW.gmina_do_roku IS NOT OLD.gmina_do_roku
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_zmiana BEFORE UPDATE ON srodek_trwaly_metoda
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.gmina_z_wykazu IS NOT OLD.gmina_z_wykazu OR NEW.metoda_dalsza IS NOT OLD.metoda_dalsza OR NEW.odpisy_przed_w_roku_gr IS NOT OLD.odpisy_przed_w_roku_gr OR NEW.miesiac_jednorazowego IS NOT OLD.miesiac_jednorazowego OR NEW.kwota_jednorazowa_gr IS NOT OLD.kwota_jednorazowa_gr OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_usun BEFORE DELETE ON srodek_trwaly_metoda
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_podmiana_wstaw BEFORE INSERT ON srodek_trwaly_metoda
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_metoda p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_podmiana_zmiana BEFORE UPDATE ON srodek_trwaly_metoda
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_metoda p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_cofa BEFORE INSERT ON srodek_trwaly_metoda
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_trwaly_metoda o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_srodek_trwaly_metoda_czynny BEFORE INSERT ON srodek_trwaly_metoda
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM srodek_trwaly_metoda s WHERE s.srodek_trwaly_id IS NEW.srodek_trwaly_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM srodek_trwaly_metoda c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Wyzwalacze srodek_wplata.
CREATE TRIGGER trg_srodek_wplata_dopinane_kpir_wpis_id BEFORE UPDATE OF kpir_wpis_id ON srodek_wplata
WHEN OLD.kpir_wpis_id IS NOT NULL AND NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_wplata_zmiana BEFORE UPDATE ON srodek_wplata
WHEN NEW.id IS NOT OLD.id OR NEW.data IS NOT OLD.data OR NEW.opis IS NOT OLD.opis OR NEW.dostawca IS NOT OLD.dostawca OR NEW.numer_dowodu IS NOT OLD.numer_dowodu OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.koszt_gr IS NOT OLD.koszt_gr OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_usun BEFORE DELETE ON srodek_wplata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_wplata_storno BEFORE INSERT ON srodek_wplata
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM srodek_wplata o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr AND NEW.koszt_gr IS -o.koszt_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_srodek_wplata_podmiana_wstaw BEFORE INSERT ON srodek_wplata
WHEN EXISTS (SELECT 1 FROM srodek_wplata p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_podmiana_zmiana BEFORE UPDATE ON srodek_wplata
WHEN EXISTS (SELECT 1 FROM srodek_wplata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Wyzwalacze srodek_wplata_powiazanie.
CREATE TRIGGER trg_srodek_wplata_powiazanie_zmiana BEFORE UPDATE ON srodek_wplata_powiazanie
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_wplata_id IS NOT OLD.srodek_wplata_id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_powiazanie_usun BEFORE DELETE ON srodek_wplata_powiazanie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_wplata_powiazanie_podmiana_wstaw BEFORE INSERT ON srodek_wplata_powiazanie
WHEN EXISTS (SELECT 1 FROM srodek_wplata_powiazanie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_powiazanie_podmiana_zmiana BEFORE UPDATE ON srodek_wplata_powiazanie
WHEN EXISTS (SELECT 1 FROM srodek_wplata_powiazanie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_powiazanie_cofa BEFORE INSERT ON srodek_wplata_powiazanie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_wplata_powiazanie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_srodek_wplata_powiazanie_czynny BEFORE INSERT ON srodek_wplata_powiazanie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM srodek_wplata_powiazanie s WHERE s.srodek_wplata_id IS NEW.srodek_wplata_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM srodek_wplata_powiazanie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Wyzwalacze srodek_wplata_cofniecie.
CREATE TRIGGER trg_srodek_wplata_cofniecie_dopinane_kpir_wpis_id BEFORE UPDATE OF kpir_wpis_id ON srodek_wplata_cofniecie
WHEN OLD.kpir_wpis_id IS NOT NULL AND NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_wplata_cofniecie_zmiana BEFORE UPDATE ON srodek_wplata_cofniecie
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_wplata_id IS NOT OLD.srodek_wplata_id OR NEW.zdarzenie IS NOT OLD.zdarzenie OR NEW.dzien IS NOT OLD.dzien OR NEW.numer_dowodu IS NOT OLD.numer_dowodu OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_cofniecie_usun BEFORE DELETE ON srodek_wplata_cofniecie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_wplata_cofniecie_podmiana_wstaw BEFORE INSERT ON srodek_wplata_cofniecie
WHEN EXISTS (SELECT 1 FROM srodek_wplata_cofniecie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_cofniecie_podmiana_zmiana BEFORE UPDATE ON srodek_wplata_cofniecie
WHEN EXISTS (SELECT 1 FROM srodek_wplata_cofniecie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_wplata_cofniecie_cofa BEFORE INSERT ON srodek_wplata_cofniecie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_wplata_cofniecie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_srodek_wplata_cofniecie_czynny BEFORE INSERT ON srodek_wplata_cofniecie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM srodek_wplata_cofniecie s WHERE s.srodek_wplata_id IS NEW.srodek_wplata_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM srodek_wplata_cofniecie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Wyzwalacze samochod_srodka.
CREATE TRIGGER trg_samochod_srodka_usun BEFORE DELETE ON samochod_srodka
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;

-- Wyzwalacze samochod_wydatek.
CREATE TRIGGER trg_samochod_wydatek_dopinane_korekta_wpis_id BEFORE UPDATE OF korekta_wpis_id ON samochod_wydatek
WHEN OLD.korekta_wpis_id IS NOT NULL AND NEW.korekta_wpis_id IS NOT OLD.korekta_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_samochod_wydatek_zmiana BEFORE UPDATE ON samochod_wydatek
WHEN NEW.id IS NOT OLD.id OR NEW.pojazd_id IS NOT OLD.pojazd_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.data IS NOT OLD.data OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.wydatek_gr IS NOT OLD.wydatek_gr OR NEW.koszt_gr IS NOT OLD.koszt_gr OR NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_samochod_wydatek_usun BEFORE DELETE ON samochod_wydatek
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_samochod_wydatek_storno BEFORE INSERT ON samochod_wydatek
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM samochod_wydatek o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.wydatek_gr IS -o.wydatek_gr AND NEW.koszt_gr IS -o.koszt_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_samochod_wydatek_podmiana_wstaw BEFORE INSERT ON samochod_wydatek
WHEN EXISTS (SELECT 1 FROM samochod_wydatek p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_samochod_wydatek_podmiana_zmiana BEFORE UPDATE ON samochod_wydatek
WHEN EXISTS (SELECT 1 FROM samochod_wydatek p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Wyzwalacze pojazd_ewidencja.
CREATE TRIGGER trg_pojazd_ewidencja_usun BEFORE DELETE ON pojazd_ewidencja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_pojazd_ewidencja_okno_wstaw BEFORE INSERT ON pojazd_ewidencja
WHEN EXISTS (SELECT 1 FROM pojazd_ewidencja p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.pojazd_id IS NEW.pojazd_id)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_pojazd_ewidencja_okno_zmiana BEFORE UPDATE ON pojazd_ewidencja
WHEN EXISTS (SELECT 1 FROM pojazd_ewidencja p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.pojazd_id IS NEW.pojazd_id)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;

-- Wyzwalacze pojazd_licznik.
CREATE TRIGGER trg_pojazd_licznik_zmiana BEFORE UPDATE ON pojazd_licznik
WHEN NEW.id IS NOT OLD.id OR NEW.ewidencja_id IS NOT OLD.ewidencja_id OR NEW.dzien IS NOT OLD.dzien OR NEW.stan_km IS NOT OLD.stan_km OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_licznik_usun BEFORE DELETE ON pojazd_licznik
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_pojazd_licznik_podmiana_wstaw BEFORE INSERT ON pojazd_licznik
WHEN EXISTS (SELECT 1 FROM pojazd_licznik p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_licznik_podmiana_zmiana BEFORE UPDATE ON pojazd_licznik
WHEN EXISTS (SELECT 1 FROM pojazd_licznik p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_licznik_cofa BEFORE INSERT ON pojazd_licznik
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM pojazd_licznik o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Wyzwalacze pojazd_przejazd.
CREATE TRIGGER trg_pojazd_przejazd_zmiana BEFORE UPDATE ON pojazd_przejazd
WHEN NEW.id IS NOT OLD.id OR NEW.ewidencja_id IS NOT OLD.ewidencja_id OR NEW.nr IS NOT OLD.nr OR NEW.dzien IS NOT OLD.dzien OR NEW.cel IS NOT OLD.cel OR NEW.skad IS NOT OLD.skad OR NEW.dokad IS NOT OLD.dokad OR NEW.km IS NOT OLD.km OR NEW.osoba IS NOT OLD.osoba OR NEW.podatnik IS NOT OLD.podatnik OR NEW.udostepnienie IS NOT OLD.udostepnienie OR NEW.licznik_wydania IS NOT OLD.licznik_wydania OR NEW.licznik_zwrotu IS NOT OLD.licznik_zwrotu OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_przejazd_usun BEFORE DELETE ON pojazd_przejazd
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_pojazd_przejazd_podmiana_wstaw BEFORE INSERT ON pojazd_przejazd
WHEN EXISTS (SELECT 1 FROM pojazd_przejazd p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_przejazd_podmiana_zmiana BEFORE UPDATE ON pojazd_przejazd
WHEN EXISTS (SELECT 1 FROM pojazd_przejazd p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_przejazd_cofa BEFORE INSERT ON pojazd_przejazd
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM pojazd_przejazd o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Wyzwalacze pojazd_potwierdzenie.
CREATE TRIGGER trg_pojazd_potwierdzenie_zmiana BEFORE UPDATE ON pojazd_potwierdzenie
WHEN NEW.id IS NOT OLD.id OR NEW.ewidencja_id IS NOT OLD.ewidencja_id OR NEW.okres IS NOT OLD.okres OR NEW.dzien IS NOT OLD.dzien OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_potwierdzenie_usun BEFORE DELETE ON pojazd_potwierdzenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_pojazd_potwierdzenie_podmiana_wstaw BEFORE INSERT ON pojazd_potwierdzenie
WHEN EXISTS (SELECT 1 FROM pojazd_potwierdzenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_potwierdzenie_podmiana_zmiana BEFORE UPDATE ON pojazd_potwierdzenie
WHEN EXISTS (SELECT 1 FROM pojazd_potwierdzenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pojazd_potwierdzenie_cofa BEFORE INSERT ON pojazd_potwierdzenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM pojazd_potwierdzenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Wyzwalacze srodek_trwaly_wykreslenie.
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_dopinane_dokument BEFORE UPDATE OF dokument ON srodek_trwaly_wykreslenie
WHEN OLD.dokument IS NOT NULL AND NEW.dokument IS NOT OLD.dokument
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_dopinane_wpis_przychod_id BEFORE UPDATE OF wpis_przychod_id ON srodek_trwaly_wykreslenie
WHEN OLD.wpis_przychod_id IS NOT NULL AND NEW.wpis_przychod_id IS NOT OLD.wpis_przychod_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_dopinane_wpis_koszt_id BEFORE UPDATE OF wpis_koszt_id ON srodek_trwaly_wykreslenie
WHEN OLD.wpis_koszt_id IS NOT NULL AND NEW.wpis_koszt_id IS NOT OLD.wpis_koszt_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_zmiana BEFORE UPDATE ON srodek_trwaly_wykreslenie
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.data IS NOT OLD.data OR NEW.przyczyna IS NOT OLD.przyczyna OR NEW.numer_ksef IS NOT OLD.numer_ksef OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.przychod_gr IS NOT OLD.przychod_gr OR NEW.koszt_gr IS NOT OLD.koszt_gr OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_usun BEFORE DELETE ON srodek_trwaly_wykreslenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_podmiana_wstaw BEFORE INSERT ON srodek_trwaly_wykreslenie
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_wykreslenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_podmiana_zmiana BEFORE UPDATE ON srodek_trwaly_wykreslenie
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_wykreslenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_cofa BEFORE INSERT ON srodek_trwaly_wykreslenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_trwaly_wykreslenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_srodek_trwaly_wykreslenie_czynny BEFORE INSERT ON srodek_trwaly_wykreslenie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM srodek_trwaly_wykreslenie s WHERE s.srodek_trwaly_id IS NEW.srodek_trwaly_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM srodek_trwaly_wykreslenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
