CREATE TABLE schemat_migracja (numer INTEGER PRIMARY KEY, nazwa TEXT NOT NULL, sha256 TEXT NOT NULL, zastosowano TEXT NOT NULL) STRICT;
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id)) STRICT;

CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY AUTOINCREMENT, czas TEXT NOT NULL, id_polecenia TEXT NOT NULL, operacja TEXT NOT NULL,
  tabela TEXT NOT NULL, wiersz_id INTEGER,          -- NULL = stary wiersz bez następcy
  przed_json TEXT, po_json TEXT,
  osoba TEXT,                                      -- NULL = przeniesiony, osoby nie zapisano
  wejscie TEXT NOT NULL,                           -- CLI, STRONA, ZDALNE, WORKER albo stara wartość source
  powod TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE INDEX ix_dziennik_polecenie ON dziennik_zdarzen (id_polecenia);
CREATE INDEX ix_dziennik_wiersz ON dziennik_zdarzen (tabela, wiersz_id);

CREATE TABLE wykonanie_operacji (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  id_polecenia TEXT NOT NULL UNIQUE CHECK (length(id_polecenia) = 32),
  id_grupy TEXT,                                   -- NULL = nie jest częścią wysyłki wielu dokumentów
  operacja TEXT NOT NULL,
  wejscie TEXT NOT NULL CHECK (wejscie IN ('CLI','STRONA','ZDALNE','WORKER')),
  osoba TEXT NOT NULL, dane_json TEXT NOT NULL, skrot_danych TEXT NOT NULL,
  podglad_json TEXT, skrot_podgladu TEXT,          -- NULL = bez potwierdzenia
  stan TEXT NOT NULL CHECK (stan IN ('zlecone','w_toku','wykonane','odmowa','niepewne','blad')),
  wynik_json TEXT, odmowa_json TEXT,
  zlecono TEXT NOT NULL, rozpoczeto TEXT, zakonczono TEXT, utworzono TEXT NOT NULL,
  CHECK ((podglad_json IS NULL) = (skrot_podgladu IS NULL)),
  CHECK ((stan = 'odmowa') = (odmowa_json IS NOT NULL)),
  CHECK ((stan IN ('zlecone','w_toku')) = (zakonczono IS NULL))) STRICT;
CREATE INDEX ix_wykonanie_operacji_otwarte ON wykonanie_operacji (operacja, skrot_danych)
  WHERE stan IN ('zlecone','w_toku','niepewne');
CREATE INDEX ix_wykonanie_operacji_grupa ON wykonanie_operacji (id_grupy) WHERE id_grupy IS NOT NULL;

CREATE TABLE plik (                                -- jedna treść to jeden wiersz
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  klucz TEXT NOT NULL UNIQUE CHECK (length(klucz) = 32 AND klucz NOT GLOB '*[^0-9a-f]*'),
  nazwa TEXT NOT NULL, typ_mime TEXT NOT NULL,
  sciezka TEXT, sha256 TEXT, rozmiar INTEGER,      -- NULL = stary program tego nie zapisał
  utworzono TEXT NOT NULL, CHECK (sciezka IS NOT NULL OR sha256 IS NOT NULL)) STRICT;
CREATE UNIQUE INDEX uq_plik_sha256 ON plik (sha256) WHERE sha256 IS NOT NULL;
CREATE TABLE plik_oczekujacy (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dziennik_id INTEGER NOT NULL REFERENCES dziennik_zdarzen (id),
  sciezka TEXT NOT NULL, bajty BLOB NOT NULL, utworzono TEXT NOT NULL) STRICT;

CREATE TABLE podmiot (
  id INTEGER PRIMARY KEY CHECK (id = 1), nip TEXT NOT NULL CHECK (length(nip) = 10 AND nip NOT GLOB '*[^0-9]*'),
  regon TEXT, krs TEXT, data_rozpoczecia TEXT NOT NULL CHECK (date(data_rozpoczecia) IS data_rozpoczecia),
  data_zakonczenia TEXT CHECK (data_zakonczenia IS NULL OR date(data_zakonczenia) IS data_zakonczenia),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE ustawienie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, klucz TEXT NOT NULL, wartosc TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE forma_prawna (
  id INTEGER PRIMARY KEY AUTOINCREMENT, forma TEXT NOT NULL CHECK (forma IN ('JDG','SPOLKA_CYWILNA','SPOLKA_ZOO')),
  ksiega TEXT NOT NULL CHECK (ksiega IN ('KPIR','EWIDENCJA_RYCZALTU','KSIEGI_RACHUNKOWE')),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE profil_pit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, forma TEXT NOT NULL CHECK (forma IN ('SKALA','LINIOWY','RYCZALT')),
  zaliczki TEXT CHECK (zaliczki IN ('miesieczne','kwartalne','uproszczone')),  -- NULL = brak odpowiedzi
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE profil_vat (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL CHECK (status IN ('czynny','zwolniony','niezarejestrowany')),
  czestotliwosc_jpk TEXT CHECK (czestotliwosc_jpk IN ('miesieczna','kwartalna')),  -- NULL = brak odpowiedzi
  metoda_kasowa INTEGER CHECK (metoda_kasowa IN (0,1)),                            -- NULL = brak odpowiedzi
  podstawa TEXT,                                                                   -- NULL = nie zapisano źródła
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE profil_urzad (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kod TEXT NOT NULL CHECK (trim(kod) <> ''),
  nazwa TEXT, adres TEXT, nip TEXT,                -- NULL = nieznane
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE profil_cit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL CHECK (status IN ('maly','rozpoczynajacy','pozostaly','ryczalt')),
  zaliczki TEXT CHECK (zaliczki IN ('miesieczna','kwartalna')), podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),  -- zaliczki NULL tylko na ryczałcie
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL,
  CHECK (status = 'ryczalt' OR zaliczki IS NOT NULL)) STRICT;
CREATE TABLE wspolnik (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  udzial_licznik INTEGER NOT NULL CHECK (udzial_licznik > 0),
  udzial_mianownik INTEGER NOT NULL CHECK (udzial_mianownik >= udzial_licznik),
  forma TEXT NOT NULL CHECK (forma IN ('LINIOWY','SKALA','RYCZALT')),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE okres_zawieszenia (                   -- długość okresu sprawdza kod z danymi FC
  id INTEGER PRIMARY KEY AUTOINCREMENT, rejestr TEXT NOT NULL CHECK (rejestr IN ('ceidg','krs')),
  podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE TRIGGER trg_okres_zawieszenia_nakladanie_wstaw BEFORE INSERT ON okres_zawieszenia WHEN NEW.wycofano IS NULL AND EXISTS (
  SELECT 1 FROM okres_zawieszenia p WHERE p.wycofano IS NULL
    AND NEW.od <= COALESCE(p."do",'9999-12-31') AND COALESCE(NEW."do",'9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okres nakłada się na istniejący.'); END;
CREATE TRIGGER trg_okres_zawieszenia_nakladanie_zmiana BEFORE UPDATE ON okres_zawieszenia WHEN NEW.wycofano IS NULL AND EXISTS (
  SELECT 1 FROM okres_zawieszenia p WHERE p.id <> NEW.id AND p.wycofano IS NULL
    AND NEW.od <= COALESCE(p."do",'9999-12-31') AND COALESCE(NEW."do",'9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okres nakłada się na istniejący.'); END;
CREATE TABLE zdarzenie_podmiotu (                  -- daty wpisane przez człowieka
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wpis_krs','zbycie_udzialow','zmiana_krs','umowa_spolki','uchwala_zatwierdzenia','wykreslenie')),
  data TEXT NOT NULL CHECK (date(data) IS data),
  forma TEXT CHECK (forma IN ('s24','notarialna')),          -- forma umowy; NULL = nie podano
  kapital_gr INTEGER, udzial_gr INTEGER, oplaty_gr INTEGER,  -- NULL = nie podano; minima są w danych FC
  bilans TEXT CHECK (bilans IS NULL OR date(bilans) IS bilans), -- dzień bilansowy uchwały; NULL = nie podano
  cofa_id INTEGER UNIQUE REFERENCES zdarzenie_podmiotu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (rodzaj <> 'umowa_spolki' OR (forma IS NOT NULL AND kapital_gr IS NOT NULL AND udzial_gr IS NOT NULL)),
  CHECK (rodzaj <> 'umowa_spolki' OR forma IS NOT 's24' OR oplaty_gr IS NOT NULL),
  CHECK (rodzaj <> 'uchwala_zatwierdzenia' OR bilans IS NOT NULL),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE osoba (                               -- NULL w danych opisowych = nie podano
  id INTEGER PRIMARY KEY AUTOINCREMENT, imie TEXT NOT NULL CHECK (trim(imie) <> ''), nazwisko TEXT NOT NULL CHECK (trim(nazwisko) <> ''),
  pesel TEXT UNIQUE CHECK (length(pesel) = 11 AND pesel NOT GLOB '*[^0-9]*'),  -- NULL = nie podano, np. cudzoziemiec bez PESEL
  rola TEXT NOT NULL CHECK (rola IN ('wlasciciel','osoba_wspolpracujaca','pracownik')),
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
  wycofano TEXT, utworzono TEXT NOT NULL,
  CHECK (rola <> 'pracownik' OR pesel IS NOT NULL)) STRICT;  -- wycofano = dawne aktywny = 0
CREATE TABLE kontrahent (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nip TEXT UNIQUE,                   -- NULL = kontrahent bez polskiego NIP
  identyfikator TEXT NOT NULL UNIQUE CHECK (length(identyfikator) > 2),   -- kod kraju i numer, np. PL1234567890
  nazwa TEXT, adres TEXT, powiazany INTEGER CHECK (powiazany IN (0,1)),   -- NULL = brak odpowiedzi
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;

CREATE TABLE obliczenie_zapisane (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  osoba_id INTEGER REFERENCES osoba (id), wspolnik_id INTEGER REFERENCES wspolnik (id),
  pochodzenie TEXT NOT NULL CHECK (pochodzenie IN ('silnik','przeniesione')), slad_json TEXT, utworzono TEXT NOT NULL,
  CHECK ((pochodzenie = 'silnik') = (slad_json IS NOT NULL))) STRICT;
CREATE TABLE obliczenie_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT, obliczenie_id INTEGER NOT NULL REFERENCES obliczenie_zapisane (id),
  klucz TEXT NOT NULL, nazwa TEXT NOT NULL, kwota_gr INTEGER NOT NULL, utworzono TEXT NOT NULL,
  UNIQUE (obliczenie_id, klucz)) STRICT;
CREATE TABLE zamkniecie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ksiega TEXT NOT NULL CHECK (ksiega IN ('kpir','ryczalt','vat','handlowe')),
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  suma_kontrolna TEXT, wersja_danych TEXT,         -- NULL = stary program nie zapisał
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),  -- NULL = zamknięcie bez kwot
  cofa_id INTEGER UNIQUE REFERENCES zamkniecie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TRIGGER trg_zamkniecie_handlowe BEFORE INSERT ON zamkniecie WHEN NEW.cofa_id IS NOT NULL AND NEW.ksiega = 'handlowe'
BEGIN SELECT RAISE(ABORT, 'baza.zamkniecie_ostateczne|Zamkniętych ksiąg handlowych nie otwiera się ponownie.'); END;

CREATE TABLE deklaracja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  osoba_id INTEGER REFERENCES osoba (id), wspolnik_id INTEGER REFERENCES wspolnik (id),
  numer_korekty INTEGER NOT NULL CHECK (numer_korekty >= 0), koryguje_id INTEGER REFERENCES deklaracja (id), powod_korekty TEXT,
  schemat TEXT, obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id), plik_id INTEGER REFERENCES plik (id),
  zatwierdzono TEXT, utworzono TEXT NOT NULL,      -- zatwierdzono = plik wydany
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL)),
  CHECK (zatwierdzono IS NULL OR plik_id IS NOT NULL)) STRICT;
CREATE UNIQUE INDEX uq_deklaracja_korekta ON deklaracja (koryguje_id) WHERE koryguje_id IS NOT NULL AND zatwierdzono IS NOT NULL;
CREATE INDEX ix_deklaracja_okres ON deklaracja (rodzaj, od, "do");
CREATE TABLE deklaracja_uzasadnienie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, okres TEXT NOT NULL,
  deklaracja_id INTEGER REFERENCES deklaracja (id), -- NULL = przeniesione, pliku nie wskazano
  nadplata_gr INTEGER, uzasadnienie TEXT NOT NULL CHECK (trim(uzasadnienie) <> ''), utworzono TEXT NOT NULL) STRICT; -- NULL = nieustalona
CREATE TABLE wysylka (                             -- jeden wiersz na próbę, zapisany przed wysłaniem
  id INTEGER PRIMARY KEY AUTOINCREMENT, id_polecenia TEXT NOT NULL UNIQUE CHECK (length(id_polecenia) = 32),
  kanal TEXT NOT NULL CHECK (kanal IN ('KSEF','JPK','EDEKLARACJE','ZUS','EMAIL')), srodowisko TEXT NOT NULL,
  rodzaj TEXT,                                     -- rodzaj wysyłki, np. doradca.podsumowanie; NULL = nie podano
  odbiorcy TEXT CHECK (odbiorcy IS NULL OR (kanal = 'EMAIL' AND trim(odbiorcy) <> '')),  -- adresy po przecinku; NULL = poza EMAIL albo w tabeli modułu
  tryb_autoryzacji TEXT, deklaracja_id INTEGER REFERENCES deklaracja (id), plik_id INTEGER REFERENCES plik (id),
  w_tym_do_zaplaty_gr INTEGER,                     -- kwota z wysłanego pliku; NULL = nie dotyczy
  rozpoczeto TEXT NOT NULL, wyslano TEXT, numer_referencyjny TEXT,  -- numer bez wyniku = wysłano, czekamy
  zakonczono TEXT, wynik TEXT CHECK (wynik IN ('przyjete','odrzucone','niedoszla')),  -- NULL = nieznany
  komunikat TEXT, upo_numer TEXT, upo_plik_id INTEGER REFERENCES plik (id), utworzono TEXT NOT NULL,
  CHECK ((zakonczono IS NULL) = (wynik IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_wysylka_otwarta_deklaracja ON wysylka (deklaracja_id) WHERE deklaracja_id IS NOT NULL AND zakonczono IS NULL;
CREATE TABLE zlozenie (                            -- złożenia odnotowane ręcznie i kanały bez wysylka
  id INTEGER PRIMARY KEY AUTOINCREMENT, kanal TEXT NOT NULL, rodzaj TEXT NOT NULL, okres TEXT, identyfikator TEXT,
  numer_dokumentu INTEGER, kwota_gr INTEGER, zlozono TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('wyslane','przyjete','odrzucone')), zrodlo TEXT NOT NULL CHECK (zrodlo IN ('program','recznie')),
  deklaracja_id INTEGER REFERENCES deklaracja (id), sciezka_potwierdzenia TEXT, sha256_pliku TEXT, uwagi TEXT,
  cofa_id INTEGER UNIQUE REFERENCES zlozenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TABLE oswiadczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, kod TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  osoba_id INTEGER REFERENCES osoba (id), wartosc TEXT NOT NULL, data_oswiadczenia TEXT, kto TEXT,
  cofa_id INTEGER UNIQUE REFERENCES oswiadczenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE kwota_wpisana (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, kod TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  osoba_id INTEGER REFERENCES osoba (id), kwota_gr INTEGER NOT NULL, zrodlo TEXT,
  cofa_id INTEGER UNIQUE REFERENCES kwota_wpisana (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE kurs_waluty (                         -- 1 waluta = kurs w_walucie
  id INTEGER PRIMARY KEY AUTOINCREMENT, cel TEXT NOT NULL CHECK (cel IN ('nbp','maly_podatnik','sme_euro','sme_waluta','oss')),  -- maly_podatnik mają tylko wiersze przeniesione
  waluta TEXT NOT NULL, w_walucie TEXT NOT NULL, na TEXT NOT NULL,  -- rok RRRR albo dzień, którego kurs dotyczy
  data_kursu TEXT NOT NULL CHECK (date(data_kursu) IS data_kursu), kurs TEXT NOT NULL,
  tabela TEXT, data_publikacji TEXT, zrodlo TEXT,
  cofa_id INTEGER UNIQUE REFERENCES kurs_waluty (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE strata (
  id INTEGER PRIMARY KEY AUTOINCREMENT, podatek TEXT NOT NULL CHECK (podatek IN ('PIT','CIT')), rok INTEGER NOT NULL,
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('dzialalnosc','najem','inne','kapitalowe')),
  osoba_id INTEGER REFERENCES osoba (id),   -- NULL = właściciel JDG albo spółka z o.o.
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0), pochodzenie TEXT NOT NULL CHECK (pochodzenie IN ('reczne','ksiegi')),
  odliczono_wczesniej_gr INTEGER, jednorazowe_wczesniej INTEGER CHECK (jednorazowe_wczesniej IN (0,1)),  -- NULL = brak odpowiedzi
  uwagi TEXT, wycofano TEXT, utworzono TEXT NOT NULL,
  CHECK ((podatek = 'PIT') = (zrodlo IN ('dzialalnosc','najem'))),
  CHECK (podatek = 'PIT' OR osoba_id IS NULL)) STRICT;
CREATE UNIQUE INDEX strata_rok ON strata (podatek, rok, zrodlo, ifnull(osoba_id, 0)) WHERE wycofano IS NULL;
CREATE TABLE strata_odliczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, strata_id INTEGER NOT NULL REFERENCES strata (id), rok INTEGER NOT NULL,
  kwota_gr INTEGER NOT NULL, jednorazowe INTEGER NOT NULL CHECK (jednorazowe IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES strata_odliczenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE zakres_skladek (                      -- nosiciela dodają zus i place
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  skladka TEXT NOT NULL CHECK (skladka IN ('emerytalne','rentowe','wypadkowe','chorobowe','zdrowotne')),
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;

CREATE TABLE dokument (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL CHECK (rodzaj IN ('faktura_sprzedazy','faktura_zakupu','wyciag_bankowy','upo','inny')),
  plik_id INTEGER NOT NULL UNIQUE REFERENCES plik (id), numer_dokumentu TEXT, nr_ksef TEXT, kontrahent_nip TEXT,
  data_dokumentu TEXT, kwota_brutto_gr INTEGER, zrodlo TEXT NOT NULL CHECK (zrodlo IN ('ksef','wystawienie','recznie','import')),
  wersja INTEGER NOT NULL, poprzednia_wersja_id INTEGER REFERENCES dokument (id),
  tabela TEXT, wiersz_id INTEGER,                  -- wpis, do którego dokument należy; NULL = jeszcze żaden
  wycofano TEXT, utworzono TEXT NOT NULL, CHECK ((tabela IS NULL) = (wiersz_id IS NULL))) STRICT;
CREATE TABLE rozstrzygniecie_duplikatu (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dokument_a_id INTEGER NOT NULL REFERENCES dokument (id),
  dokument_b_id INTEGER NOT NULL REFERENCES dokument (id), rozstrzygniecie TEXT NOT NULL CHECK (rozstrzygniecie IN ('duplikat','nie_duplikat')),
  cofa_id INTEGER UNIQUE REFERENCES rozstrzygniecie_duplikatu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (dokument_a_id < dokument_b_id), CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE umowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL CHECK (rodzaj IN ('umowa','polisa')), nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  kontrahent TEXT, numer TEXT, data_wygasniecia TEXT CHECK (data_wygasniecia IS NULL OR date(data_wygasniecia) IS data_wygasniecia),
  bezterminowa INTEGER NOT NULL CHECK (bezterminowa IN (0,1)), zamknieta_dnia TEXT, dokument_id INTEGER REFERENCES dokument (id),
  uwagi TEXT, wycofano TEXT, utworzono TEXT NOT NULL, CHECK ((bezterminowa = 1) = (data_wygasniecia IS NULL))) STRICT;
CREATE TABLE kopia_zapasowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zrzut','integralnosc','odtworzenie','wysylka')),
  udane INTEGER NOT NULL CHECK (udane IN (0,1)), nazwa_pliku TEXT, sha256 TEXT, rozmiar INTEGER, lokalizacja TEXT, szczegoly TEXT,
  wykonano TEXT NOT NULL, utworzono TEXT NOT NULL) STRICT;

CREATE TABLE wplata (                              -- wpłata do urzędu
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, data TEXT NOT NULL CHECK (date(data) IS data),
  okres TEXT NOT NULL CHECK (date(okres || '-01') IS okres || '-01'), kwota_gr INTEGER NOT NULL, uwagi TEXT,
  dokument_id INTEGER REFERENCES dokument (id),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES wplata (id), powod_korekty TEXT, utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)), CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_wplata_storno ON wplata (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE TABLE zaplata (                             -- zapłata faktury; zwrot ma znak ujemny
  id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL CHECK (date(data) IS data),
  kwota_gr INTEGER,                                -- NULL = wartości w złotych nie ustalono
  waluta TEXT NOT NULL, kwota_wal TEXT,            -- kwota_wal NULL = zapłata w PLN
  sposob TEXT NOT NULL CHECK (sposob IN ('wyciag','poza_rachunkiem','wpis_reczny')),
  podzielona INTEGER CHECK (podzielona IN (0,1)),  -- mechanizm podzielonej płatności; NULL = nie rozstrzygnięto
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES zaplata (id), powod_korekty TEXT, utworzono TEXT NOT NULL,
  CHECK ((waluta = 'PLN') = (kwota_wal IS NULL)), CHECK (kwota_gr IS NOT NULL OR kwota_wal IS NOT NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)), CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_zaplata_storno ON zaplata (koryguje_id) WHERE rodzaj_zapisu = 'storno';

CREATE TRIGGER trg_dziennik_zdarzen_zmiana BEFORE UPDATE ON dziennik_zdarzen
WHEN NEW.id IS NOT OLD.id OR NEW.czas IS NOT OLD.czas OR NEW.id_polecenia IS NOT OLD.id_polecenia OR NEW.operacja IS NOT OLD.operacja OR NEW.tabela IS NOT OLD.tabela OR NEW.wiersz_id IS NOT OLD.wiersz_id OR NEW.przed_json IS NOT OLD.przed_json OR NEW.po_json IS NOT OLD.po_json OR NEW.osoba IS NOT OLD.osoba OR NEW.wejscie IS NOT OLD.wejscie OR NEW.powod IS NOT OLD.powod OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dziennik_zdarzen_usun BEFORE DELETE ON dziennik_zdarzen
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_dziennik_zdarzen_podmiana_wstaw BEFORE INSERT ON dziennik_zdarzen
WHEN EXISTS (SELECT 1 FROM dziennik_zdarzen p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dziennik_zdarzen_podmiana_zmiana BEFORE UPDATE ON dziennik_zdarzen
WHEN EXISTS (SELECT 1 FROM dziennik_zdarzen p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_plik_dopinane_sha256 BEFORE UPDATE OF sha256 ON plik
WHEN OLD.sha256 IS NOT NULL AND NEW.sha256 IS NOT OLD.sha256
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_plik_dopinane_rozmiar BEFORE UPDATE OF rozmiar ON plik
WHEN OLD.rozmiar IS NOT NULL AND NEW.rozmiar IS NOT OLD.rozmiar
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_plik_zmiana BEFORE UPDATE ON plik
WHEN NEW.id IS NOT OLD.id OR NEW.klucz IS NOT OLD.klucz OR NEW.nazwa IS NOT OLD.nazwa OR NEW.typ_mime IS NOT OLD.typ_mime OR NEW.sciezka IS NOT OLD.sciezka OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_plik_usun BEFORE DELETE ON plik
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_plik_podmiana_wstaw BEFORE INSERT ON plik
WHEN EXISTS (SELECT 1 FROM plik p WHERE (p.id = NEW.id OR (p.klucz = NEW.klucz) OR (p.sha256 = NEW.sha256 AND p.sha256 IS NOT NULL AND NEW.sha256 IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_plik_podmiana_zmiana BEFORE UPDATE ON plik
WHEN EXISTS (SELECT 1 FROM plik p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.klucz = NEW.klucz) OR (p.sha256 = NEW.sha256 AND p.sha256 IS NOT NULL AND NEW.sha256 IS NOT NULL)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_podmiot_usun BEFORE DELETE ON podmiot
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ustawienie_usun BEFORE DELETE ON ustawienie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ustawienie_okno_wstaw BEFORE INSERT ON ustawienie
WHEN EXISTS (SELECT 1 FROM ustawienie p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.klucz IS NEW.klucz)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_ustawienie_okno_zmiana BEFORE UPDATE ON ustawienie
WHEN EXISTS (SELECT 1 FROM ustawienie p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.klucz IS NEW.klucz)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_forma_prawna_usun BEFORE DELETE ON forma_prawna
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_forma_prawna_zamkniety BEFORE INSERT ON forma_prawna
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir', 'ryczalt', 'vat', 'handlowe') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_forma_prawna_okno_wstaw BEFORE INSERT ON forma_prawna
WHEN EXISTS (SELECT 1 FROM forma_prawna p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_forma_prawna_okno_zmiana BEFORE UPDATE ON forma_prawna
WHEN EXISTS (SELECT 1 FROM forma_prawna p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_pit_usun BEFORE DELETE ON profil_pit
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_profil_pit_zamkniety BEFORE INSERT ON profil_pit
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir', 'ryczalt') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_profil_pit_okno_wstaw BEFORE INSERT ON profil_pit
WHEN EXISTS (SELECT 1 FROM profil_pit p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_pit_okno_zmiana BEFORE UPDATE ON profil_pit
WHEN EXISTS (SELECT 1 FROM profil_pit p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_vat_usun BEFORE DELETE ON profil_vat
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_profil_vat_zamkniety BEFORE INSERT ON profil_vat
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('vat') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_profil_vat_okno_wstaw BEFORE INSERT ON profil_vat
WHEN EXISTS (SELECT 1 FROM profil_vat p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_vat_okno_zmiana BEFORE UPDATE ON profil_vat
WHEN EXISTS (SELECT 1 FROM profil_vat p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_urzad_usun BEFORE DELETE ON profil_urzad
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_profil_urzad_okno_wstaw BEFORE INSERT ON profil_urzad
WHEN EXISTS (SELECT 1 FROM profil_urzad p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_urzad_okno_zmiana BEFORE UPDATE ON profil_urzad
WHEN EXISTS (SELECT 1 FROM profil_urzad p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_cit_usun BEFORE DELETE ON profil_cit
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_profil_cit_zamkniety BEFORE INSERT ON profil_cit
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('handlowe') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_profil_cit_okno_wstaw BEFORE INSERT ON profil_cit
WHEN EXISTS (SELECT 1 FROM profil_cit p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_profil_cit_okno_zmiana BEFORE UPDATE ON profil_cit
WHEN EXISTS (SELECT 1 FROM profil_cit p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_wspolnik_usun BEFORE DELETE ON wspolnik
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wspolnik_zamkniety BEFORE INSERT ON wspolnik
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir', 'ryczalt') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_wspolnik_okno_wstaw BEFORE INSERT ON wspolnik
WHEN EXISTS (SELECT 1 FROM wspolnik p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.nazwa IS NEW.nazwa)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_wspolnik_okno_zmiana BEFORE UPDATE ON wspolnik
WHEN EXISTS (SELECT 1 FROM wspolnik p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.nazwa IS NEW.nazwa)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_okres_zawieszenia_usun BEFORE DELETE ON okres_zawieszenia
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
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
CREATE TRIGGER trg_osoba_usun BEFORE DELETE ON osoba
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kontrahent_usun BEFORE DELETE ON kontrahent
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_obliczenie_zapisane_zmiana BEFORE UPDATE ON obliczenie_zapisane
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.wspolnik_id IS NOT OLD.wspolnik_id OR NEW.pochodzenie IS NOT OLD.pochodzenie OR NEW.slad_json IS NOT OLD.slad_json OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_obliczenie_zapisane_usun BEFORE DELETE ON obliczenie_zapisane
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_obliczenie_zapisane_podmiana_wstaw BEFORE INSERT ON obliczenie_zapisane
WHEN EXISTS (SELECT 1 FROM obliczenie_zapisane p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_obliczenie_zapisane_podmiana_zmiana BEFORE UPDATE ON obliczenie_zapisane
WHEN EXISTS (SELECT 1 FROM obliczenie_zapisane p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_obliczenie_kwota_zmiana BEFORE UPDATE ON obliczenie_kwota
WHEN NEW.id IS NOT OLD.id OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.klucz IS NOT OLD.klucz OR NEW.nazwa IS NOT OLD.nazwa OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_obliczenie_kwota_usun BEFORE DELETE ON obliczenie_kwota
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_obliczenie_kwota_podmiana_wstaw BEFORE INSERT ON obliczenie_kwota
WHEN EXISTS (SELECT 1 FROM obliczenie_kwota p WHERE (p.id = NEW.id OR (p.obliczenie_id = NEW.obliczenie_id AND p.klucz = NEW.klucz)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_obliczenie_kwota_podmiana_zmiana BEFORE UPDATE ON obliczenie_kwota
WHEN EXISTS (SELECT 1 FROM obliczenie_kwota p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.obliczenie_id = NEW.obliczenie_id AND p.klucz = NEW.klucz)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zamkniecie_zmiana BEFORE UPDATE ON zamkniecie
WHEN NEW.id IS NOT OLD.id OR NEW.ksiega IS NOT OLD.ksiega OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.suma_kontrolna IS NOT OLD.suma_kontrolna OR NEW.wersja_danych IS NOT OLD.wersja_danych OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zamkniecie_usun BEFORE DELETE ON zamkniecie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zamkniecie_podmiana_wstaw BEFORE INSERT ON zamkniecie
WHEN EXISTS (SELECT 1 FROM zamkniecie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zamkniecie_podmiana_zmiana BEFORE UPDATE ON zamkniecie
WHEN EXISTS (SELECT 1 FROM zamkniecie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zamkniecie_cofa BEFORE INSERT ON zamkniecie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zamkniecie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_zamkniecie_czynny BEFORE INSERT ON zamkniecie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM zamkniecie s WHERE s.ksiega IS NEW.ksiega AND s.od IS NEW.od AND s."do" IS NEW."do" AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_deklaracja_zmiana BEFORE UPDATE ON deklaracja
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.wspolnik_id IS NOT OLD.wspolnik_id OR NEW.numer_korekty IS NOT OLD.numer_korekty OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.schemat IS NOT OLD.schemat OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.plik_id IS NOT OLD.plik_id OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_deklaracja_usun BEFORE DELETE ON deklaracja
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_deklaracja_wstaw BEFORE INSERT ON deklaracja
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_deklaracja_podmiana_wstaw BEFORE INSERT ON deklaracja
WHEN EXISTS (SELECT 1 FROM deklaracja p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.koryguje_id IS NOT NULL AND p.zatwierdzono IS NOT NULL AND NEW.koryguje_id IS NOT NULL AND NEW.zatwierdzono IS NOT NULL)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_deklaracja_podmiana_zmiana BEFORE UPDATE ON deklaracja
WHEN EXISTS (SELECT 1 FROM deklaracja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.koryguje_id IS NOT NULL AND p.zatwierdzono IS NOT NULL AND NEW.koryguje_id IS NOT NULL AND NEW.zatwierdzono IS NOT NULL)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_deklaracja_uzasadnienie_zmiana BEFORE UPDATE ON deklaracja_uzasadnienie
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.okres IS NOT OLD.okres OR NEW.deklaracja_id IS NOT OLD.deklaracja_id OR NEW.nadplata_gr IS NOT OLD.nadplata_gr OR NEW.uzasadnienie IS NOT OLD.uzasadnienie OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_deklaracja_uzasadnienie_usun BEFORE DELETE ON deklaracja_uzasadnienie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_deklaracja_uzasadnienie_podmiana_wstaw BEFORE INSERT ON deklaracja_uzasadnienie
WHEN EXISTS (SELECT 1 FROM deklaracja_uzasadnienie p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_deklaracja_uzasadnienie_podmiana_zmiana BEFORE UPDATE ON deklaracja_uzasadnienie
WHEN EXISTS (SELECT 1 FROM deklaracja_uzasadnienie p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wysylka_dopinane_wyslano BEFORE UPDATE OF wyslano ON wysylka
WHEN OLD.wyslano IS NOT NULL AND NEW.wyslano IS NOT OLD.wyslano
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_dopinane_numer_referencyjny BEFORE UPDATE OF numer_referencyjny ON wysylka
WHEN OLD.numer_referencyjny IS NOT NULL AND NEW.numer_referencyjny IS NOT OLD.numer_referencyjny
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_dopinane_zakonczono BEFORE UPDATE OF zakonczono ON wysylka
WHEN OLD.zakonczono IS NOT NULL AND NEW.zakonczono IS NOT OLD.zakonczono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_dopinane_wynik BEFORE UPDATE OF wynik ON wysylka
WHEN OLD.wynik IS NOT NULL AND NEW.wynik IS NOT OLD.wynik
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_dopinane_komunikat BEFORE UPDATE OF komunikat ON wysylka
WHEN OLD.komunikat IS NOT NULL AND NEW.komunikat IS NOT OLD.komunikat
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_dopinane_upo_numer BEFORE UPDATE OF upo_numer ON wysylka
WHEN OLD.upo_numer IS NOT NULL AND NEW.upo_numer IS NOT OLD.upo_numer
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_dopinane_upo_plik_id BEFORE UPDATE OF upo_plik_id ON wysylka
WHEN OLD.upo_plik_id IS NOT NULL AND NEW.upo_plik_id IS NOT OLD.upo_plik_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wysylka_zmiana BEFORE UPDATE ON wysylka
WHEN NEW.id IS NOT OLD.id OR NEW.id_polecenia IS NOT OLD.id_polecenia OR NEW.kanal IS NOT OLD.kanal OR NEW.srodowisko IS NOT OLD.srodowisko OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.odbiorcy IS NOT OLD.odbiorcy OR NEW.tryb_autoryzacji IS NOT OLD.tryb_autoryzacji OR NEW.deklaracja_id IS NOT OLD.deklaracja_id OR NEW.plik_id IS NOT OLD.plik_id OR NEW.w_tym_do_zaplaty_gr IS NOT OLD.w_tym_do_zaplaty_gr OR NEW.rozpoczeto IS NOT OLD.rozpoczeto OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wysylka_usun BEFORE DELETE ON wysylka
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wysylka_podmiana_wstaw BEFORE INSERT ON wysylka
WHEN EXISTS (SELECT 1 FROM wysylka p WHERE (p.id = NEW.id OR (p.id_polecenia = NEW.id_polecenia) OR (p.deklaracja_id = NEW.deklaracja_id AND p.deklaracja_id IS NOT NULL AND p.zakonczono IS NULL AND NEW.deklaracja_id IS NOT NULL AND NEW.zakonczono IS NULL)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wysylka_podmiana_zmiana BEFORE UPDATE ON wysylka
WHEN EXISTS (SELECT 1 FROM wysylka p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.id_polecenia = NEW.id_polecenia) OR (p.deklaracja_id = NEW.deklaracja_id AND p.deklaracja_id IS NOT NULL AND p.zakonczono IS NULL AND NEW.deklaracja_id IS NOT NULL AND NEW.zakonczono IS NULL)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zlozenie_zmiana BEFORE UPDATE ON zlozenie
WHEN NEW.id IS NOT OLD.id OR NEW.kanal IS NOT OLD.kanal OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.okres IS NOT OLD.okres OR NEW.identyfikator IS NOT OLD.identyfikator OR NEW.numer_dokumentu IS NOT OLD.numer_dokumentu OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.zlozono IS NOT OLD.zlozono OR NEW.status IS NOT OLD.status OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.deklaracja_id IS NOT OLD.deklaracja_id OR NEW.sciezka_potwierdzenia IS NOT OLD.sciezka_potwierdzenia OR NEW.sha256_pliku IS NOT OLD.sha256_pliku OR NEW.uwagi IS NOT OLD.uwagi OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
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
CREATE TRIGGER trg_oswiadczenie_zmiana BEFORE UPDATE ON oswiadczenie
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.kod IS NOT OLD.kod OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.wartosc IS NOT OLD.wartosc OR NEW.data_oswiadczenia IS NOT OLD.data_oswiadczenia OR NEW.kto IS NOT OLD.kto OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_oswiadczenie_usun BEFORE DELETE ON oswiadczenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_oswiadczenie_podmiana_wstaw BEFORE INSERT ON oswiadczenie
WHEN EXISTS (SELECT 1 FROM oswiadczenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_oswiadczenie_podmiana_zmiana BEFORE UPDATE ON oswiadczenie
WHEN EXISTS (SELECT 1 FROM oswiadczenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_oswiadczenie_cofa BEFORE INSERT ON oswiadczenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM oswiadczenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_oswiadczenie_czynny BEFORE INSERT ON oswiadczenie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM oswiadczenie s WHERE s.rodzaj IS NEW.rodzaj AND s.kod IS NEW.kod AND s.od IS NEW.od AND s."do" IS NEW."do" AND s.osoba_id IS NEW.osoba_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM oswiadczenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_kwota_wpisana_zmiana BEFORE UPDATE ON kwota_wpisana
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.kod IS NOT OLD.kod OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kwota_wpisana_usun BEFORE DELETE ON kwota_wpisana
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kwota_wpisana_podmiana_wstaw BEFORE INSERT ON kwota_wpisana
WHEN EXISTS (SELECT 1 FROM kwota_wpisana p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kwota_wpisana_podmiana_zmiana BEFORE UPDATE ON kwota_wpisana
WHEN EXISTS (SELECT 1 FROM kwota_wpisana p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kwota_wpisana_cofa BEFORE INSERT ON kwota_wpisana
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM kwota_wpisana o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_kwota_wpisana_czynny BEFORE INSERT ON kwota_wpisana
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM kwota_wpisana s WHERE s.rodzaj IS NEW.rodzaj AND s.kod IS NEW.kod AND s.od IS NEW.od AND s."do" IS NEW."do" AND s.osoba_id IS NEW.osoba_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM kwota_wpisana c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_kurs_waluty_zmiana BEFORE UPDATE ON kurs_waluty
WHEN NEW.id IS NOT OLD.id OR NEW.cel IS NOT OLD.cel OR NEW.waluta IS NOT OLD.waluta OR NEW.w_walucie IS NOT OLD.w_walucie OR NEW.na IS NOT OLD.na OR NEW.data_kursu IS NOT OLD.data_kursu OR NEW.kurs IS NOT OLD.kurs OR NEW.tabela IS NOT OLD.tabela OR NEW.data_publikacji IS NOT OLD.data_publikacji OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kurs_waluty_usun BEFORE DELETE ON kurs_waluty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kurs_waluty_podmiana_wstaw BEFORE INSERT ON kurs_waluty
WHEN EXISTS (SELECT 1 FROM kurs_waluty p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kurs_waluty_podmiana_zmiana BEFORE UPDATE ON kurs_waluty
WHEN EXISTS (SELECT 1 FROM kurs_waluty p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kurs_waluty_cofa BEFORE INSERT ON kurs_waluty
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM kurs_waluty o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_kurs_waluty_czynny BEFORE INSERT ON kurs_waluty
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM kurs_waluty s WHERE s.cel IS NEW.cel AND s.waluta IS NEW.waluta AND s.w_walucie IS NEW.w_walucie AND s.na IS NEW.na AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM kurs_waluty c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_strata_usun BEFORE DELETE ON strata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_strata_odliczenie_zmiana BEFORE UPDATE ON strata_odliczenie
WHEN NEW.id IS NOT OLD.id OR NEW.strata_id IS NOT OLD.strata_id OR NEW.rok IS NOT OLD.rok OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.jednorazowe IS NOT OLD.jednorazowe OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_strata_odliczenie_usun BEFORE DELETE ON strata_odliczenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_strata_odliczenie_podmiana_wstaw BEFORE INSERT ON strata_odliczenie
WHEN EXISTS (SELECT 1 FROM strata_odliczenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_strata_odliczenie_podmiana_zmiana BEFORE UPDATE ON strata_odliczenie
WHEN EXISTS (SELECT 1 FROM strata_odliczenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_strata_odliczenie_cofa BEFORE INSERT ON strata_odliczenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM strata_odliczenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_strata_odliczenie_czynny BEFORE INSERT ON strata_odliczenie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM strata_odliczenie s WHERE s.strata_id IS NEW.strata_id AND s.rok IS NEW.rok AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM strata_odliczenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_zakres_skladek_usun BEFORE DELETE ON zakres_skladek
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_dokument_usun BEFORE DELETE ON dokument
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_rozstrzygniecie_duplikatu_zmiana BEFORE UPDATE ON rozstrzygniecie_duplikatu
WHEN NEW.id IS NOT OLD.id OR NEW.dokument_a_id IS NOT OLD.dokument_a_id OR NEW.dokument_b_id IS NOT OLD.dokument_b_id OR NEW.rozstrzygniecie IS NOT OLD.rozstrzygniecie OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rozstrzygniecie_duplikatu_usun BEFORE DELETE ON rozstrzygniecie_duplikatu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_rozstrzygniecie_duplikatu_podmiana_wstaw BEFORE INSERT ON rozstrzygniecie_duplikatu
WHEN EXISTS (SELECT 1 FROM rozstrzygniecie_duplikatu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rozstrzygniecie_duplikatu_podmiana_zmiana BEFORE UPDATE ON rozstrzygniecie_duplikatu
WHEN EXISTS (SELECT 1 FROM rozstrzygniecie_duplikatu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rozstrzygniecie_duplikatu_cofa BEFORE INSERT ON rozstrzygniecie_duplikatu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM rozstrzygniecie_duplikatu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_rozstrzygniecie_duplikatu_czynny BEFORE INSERT ON rozstrzygniecie_duplikatu
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM rozstrzygniecie_duplikatu s WHERE s.dokument_a_id IS NEW.dokument_a_id AND s.dokument_b_id IS NEW.dokument_b_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM rozstrzygniecie_duplikatu c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_umowa_usun BEFORE DELETE ON umowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kopia_zapasowa_zmiana BEFORE UPDATE ON kopia_zapasowa
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.udane IS NOT OLD.udane OR NEW.nazwa_pliku IS NOT OLD.nazwa_pliku OR NEW.sha256 IS NOT OLD.sha256 OR NEW.rozmiar IS NOT OLD.rozmiar OR NEW.lokalizacja IS NOT OLD.lokalizacja OR NEW.szczegoly IS NOT OLD.szczegoly OR NEW.wykonano IS NOT OLD.wykonano OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kopia_zapasowa_usun BEFORE DELETE ON kopia_zapasowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kopia_zapasowa_podmiana_wstaw BEFORE INSERT ON kopia_zapasowa
WHEN EXISTS (SELECT 1 FROM kopia_zapasowa p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kopia_zapasowa_podmiana_zmiana BEFORE UPDATE ON kopia_zapasowa
WHEN EXISTS (SELECT 1 FROM kopia_zapasowa p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_dopinane_dokument_id BEFORE UPDATE OF dokument_id ON wplata
WHEN OLD.dokument_id IS NOT NULL AND NEW.dokument_id IS NOT OLD.dokument_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_zmiana BEFORE UPDATE ON wplata
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.okres IS NOT OLD.okres OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.uwagi IS NOT OLD.uwagi OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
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
CREATE TRIGGER trg_zaplata_dopinane_podzielona BEFORE UPDATE OF podzielona ON zaplata
WHEN OLD.podzielona IS NOT NULL AND NEW.podzielona IS NOT OLD.podzielona
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_zaplata_zmiana BEFORE UPDATE ON zaplata
WHEN NEW.id IS NOT OLD.id OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.sposob IS NOT OLD.sposob OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaplata_usun BEFORE DELETE ON zaplata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zaplata_storno BEFORE INSERT ON zaplata
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM zaplata o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_zaplata_podmiana_wstaw BEFORE INSERT ON zaplata
WHEN EXISTS (SELECT 1 FROM zaplata p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zaplata_podmiana_zmiana BEFORE UPDATE ON zaplata
WHEN EXISTS (SELECT 1 FROM zaplata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
