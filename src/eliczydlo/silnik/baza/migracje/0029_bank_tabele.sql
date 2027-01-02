CREATE TABLE rachunek_bankowy (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  czyj TEXT NOT NULL CHECK (czyj IN ('wlasny','kontrahent')),
  nip TEXT,                         -- NULL = NIP właściciela nieznany
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  numer TEXT NOT NULL,              -- tak, jak podano
  numer_norm TEXT NOT NULL,         -- wynik znormalizuj()
  bank TEXT,                        -- NULL = nazwy banku nie podano
  waluta TEXT CHECK (waluta IS NULL OR waluta GLOB '[A-Z][A-Z][A-Z]'),  -- NULL = nieznana
  rodzaj TEXT CHECK (rodzaj IN ('rozliczeniowy','vat','inny')),         -- NULL = nie podano
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('recznie','wyciag','wykaz','faktura')),
  zrodlo_dzien TEXT CHECK (zrodlo_dzien IS NULL OR date(zrodlo_dzien) IS zrodlo_dzien),
  domyslny INTEGER NOT NULL CHECK (domyslny IN (0,1)),
  od TEXT, "do" TEXT,               -- NULL = dnia nie podano
  wycofano TEXT, powod_wycofania TEXT, utworzono TEXT NOT NULL,
  CHECK (domyslny = 0 OR (czyj = 'wlasny' AND wycofano IS NULL)),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_rachunek_bankowy_numer ON rachunek_bankowy (numer_norm);
CREATE UNIQUE INDEX uq_rachunek_bankowy_domyslny ON rachunek_bankowy (domyslny) WHERE domyslny = 1;
CREATE TABLE kontrahent_sprawdzenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('status_vat','rachunek','vies')),
  nip TEXT NOT NULL,                -- przy vies z kodem kraju
  rachunek_podany TEXT, rachunek TEXT,
  na_dzien TEXT NOT NULL CHECK (date(na_dzien) IS na_dzien),
  wynik INTEGER CHECK (wynik IN (0,1)),   -- NULL = nie udało się zapytać
  id_zapytania TEXT, chwila_zapytania TEXT, blad TEXT,
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id), kwota_transakcji_gr INTEGER,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj = 'rachunek') = (rachunek IS NOT NULL)),
  CHECK (wynik IS NOT NULL OR blad IS NOT NULL)) STRICT;
CREATE TABLE zawiadomienie_zaw_nr (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nip TEXT NOT NULL, rachunek TEXT NOT NULL,
  pierwszy_przelew TEXT CHECK (pierwszy_przelew IS NULL OR date(pierwszy_przelew) IS pierwszy_przelew), -- NULL = wiersz przeniesiony
  data_zlozenia TEXT NOT NULL CHECK (date(data_zlozenia) IS data_zlozenia),
  koryguje_id INTEGER REFERENCES zawiadomienie_zaw_nr (id), powod_korekty TEXT,
  zatwierdzono TEXT, utworzono TEXT NOT NULL,
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_zawiadomienie_zaw_nr_korekta ON zawiadomienie_zaw_nr (koryguje_id) WHERE koryguje_id IS NOT NULL AND zatwierdzono IS NOT NULL;
CREATE TABLE wyciag (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rachunek TEXT NOT NULL,  -- numer znormalizowany
  format TEXT NOT NULL CHECK (format IN ('mt940','csv')), numer TEXT,
  waluta TEXT, saldo_otwarcia_wal TEXT, saldo_zamkniecia_wal TEXT, -- NULL = plik nie podał
  data_otwarcia TEXT, data_zamkniecia TEXT, suma_pliku_wal TEXT,   -- suma NULL = wiersz przeniesiony
  nazwa_pliku TEXT NOT NULL, plik_id INTEGER REFERENCES plik (id), -- NULL = wiersz przeniesiony
  skrot TEXT NOT NULL UNIQUE,
  skrot_poprzedni TEXT,                                            -- NULL = wczytany w nowym programie
  utworzono TEXT NOT NULL) STRICT;
CREATE TABLE wyciag_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wyciag_id INTEGER REFERENCES wyciag (id),        -- NULL = wiersz przeniesiony
  kolejnosc INTEGER,                               -- NULL jak wyżej; w pliku od 1
  rachunek TEXT NOT NULL, waluta TEXT,             -- waluta z pliku; NULL = plik jej nie podał
  data_waluty TEXT NOT NULL CHECK (date(data_waluty) IS data_waluty),
  data_ksiegowania TEXT CHECK (data_ksiegowania IS NULL OR date(data_ksiegowania) IS data_ksiegowania),
  kwota_wal TEXT NOT NULL, saldo_po_wal TEXT,      -- dodatnia = wpływ, ujemna = wypływ
  opis TEXT NOT NULL, kontrahent_nazwa TEXT, kontrahent_rachunek TEXT, referencja TEXT,
  skrot TEXT NOT NULL UNIQUE,
  skrot_poprzedni TEXT,                            -- NULL = wczytana w nowym programie
  utworzono TEXT NOT NULL) STRICT;
CREATE INDEX ix_wyciag_pozycja_dzien ON wyciag_pozycja (rachunek, data_waluty);
CREATE TABLE wyciag_rozjazd_decyzja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, wyciag_id INTEGER NOT NULL REFERENCES wyciag (id),
  poprzedni_wyciag_id INTEGER REFERENCES wyciag (id),  -- NULL = rozjazd wewnątrz wyciągu
  roznica_wal TEXT,                                    -- NULL = wiersz przeniesiony
  powod TEXT NOT NULL CHECK (trim(powod) <> ''),
  cofa_id INTEGER UNIQUE REFERENCES wyciag_rozjazd_decyzja (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE wyciag_pozycja_decyzja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wplata','prowizja','bez_faktury','nie_ta_faktura','nadplata','czesci','zaliczka')),
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id),
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  decyzja TEXT NOT NULL CHECK (decyzja IN ('przyjeta','odrzucona')),
  rodzaj_platnosci TEXT, okres TEXT, data_wplaty TEXT, uzasadnienie TEXT,
  cofa_id INTEGER UNIQUE REFERENCES wyciag_pozycja_decyzja (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (faktura_sprzedazy_id IS NULL OR faktura_zakupu_id IS NULL),
  CHECK (rodzaj <> 'zaliczka' OR faktura_sprzedazy_id IS NOT NULL),
  CHECK ((rodzaj IN ('nie_ta_faktura','nadplata','czesci','zaliczka')) = (faktura_sprzedazy_id IS NOT NULL OR faktura_zakupu_id IS NOT NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE wyciag_pozycja_wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
  wplata_id INTEGER NOT NULL REFERENCES wplata (id),
  wplata_utworzona INTEGER NOT NULL CHECK (wplata_utworzona IN (0,1)),  -- 0 = wpłata wpisana wcześniej ręcznie
  cofa_id INTEGER UNIQUE REFERENCES wyciag_pozycja_wplata (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;
CREATE TABLE bank_regula (
  id INTEGER PRIMARY KEY AUTOINCREMENT, wzorzec TEXT NOT NULL CHECK (trim(wzorzec) <> ''),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('podatek','zus','prowizja')), etykieta TEXT NOT NULL,
  z_pozycji_id INTEGER REFERENCES wyciag_pozycja (id),  -- NULL = reguła przeniesiona
  wycofano TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX uq_bank_regula_wzorzec ON bank_regula (wzorzec) WHERE wycofano IS NULL;
ALTER TABLE zaplata ADD COLUMN wyciag_pozycja_id INTEGER REFERENCES wyciag_pozycja (id)
  CHECK ((sposob = 'wyciag') = (wyciag_pozycja_id IS NOT NULL));
ALTER TABLE zaplata ADD COLUMN wyciag_kwota_wal TEXT   -- część przelewu w walucie rachunku, dodatnia
  CHECK ((wyciag_pozycja_id IS NULL) = (wyciag_kwota_wal IS NULL));
ALTER TABLE wplata ADD COLUMN wyciag_pozycja_id INTEGER REFERENCES wyciag_pozycja (id);
ALTER TABLE wplata ADD COLUMN pewnosc TEXT CHECK (pewnosc IN ('pewne','niepewne'))
  CHECK ((wyciag_pozycja_id IS NULL) = (pewnosc IS NULL));
-- Zdjęcie wyzwalaczy wzorcowych po dodaniu kolumn (zaplata, wplata).
DROP TRIGGER trg_wplata_dopinane_dokument_id;
DROP TRIGGER trg_wplata_podmiana_wstaw;
DROP TRIGGER trg_wplata_podmiana_zmiana;
DROP TRIGGER trg_wplata_storno;
DROP TRIGGER trg_wplata_usun;
DROP TRIGGER trg_wplata_zmiana;
DROP TRIGGER trg_zaplata_dopinane_podzielona;
DROP TRIGGER trg_zaplata_podmiana_wstaw;
DROP TRIGGER trg_zaplata_podmiana_zmiana;
DROP TRIGGER trg_zaplata_storno;
DROP TRIGGER trg_zaplata_usun;
DROP TRIGGER trg_zaplata_zmiana;
-- zaplata
CREATE TRIGGER trg_zaplata_dopinane_podzielona BEFORE UPDATE OF podzielona ON zaplata
WHEN OLD.podzielona IS NOT NULL AND NEW.podzielona IS NOT OLD.podzielona
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_zaplata_zmiana BEFORE UPDATE ON zaplata
WHEN NEW.id IS NOT OLD.id OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.sposob IS NOT OLD.sposob OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.wyciag_pozycja_id IS NOT OLD.wyciag_pozycja_id OR NEW.wyciag_kwota_wal IS NOT OLD.wyciag_kwota_wal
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
CREATE TRIGGER trg_zaplata_czynny BEFORE INSERT ON zaplata
WHEN NEW.rodzaj_zapisu <> 'storno' AND NEW.wyciag_pozycja_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM zaplata s WHERE s.wyciag_pozycja_id IS NEW.wyciag_pozycja_id AND s.faktura_sprzedazy_id IS NEW.faktura_sprzedazy_id AND s.faktura_zakupu_id IS NEW.faktura_zakupu_id AND s.wyciag_pozycja_id IS NOT NULL AND s.rodzaj_zapisu <> 'storno'
    AND NOT EXISTS (SELECT 1 FROM zaplata c WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno'))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
-- wplata
CREATE TRIGGER trg_wplata_dopinane_wyciag_pozycja_id BEFORE UPDATE OF wyciag_pozycja_id ON wplata
WHEN OLD.wyciag_pozycja_id IS NOT NULL AND NEW.wyciag_pozycja_id IS NOT OLD.wyciag_pozycja_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_pewnosc BEFORE UPDATE OF pewnosc ON wplata
WHEN OLD.pewnosc IS NOT NULL AND NEW.pewnosc IS NOT OLD.pewnosc
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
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
CREATE TRIGGER trg_wplata_czynny BEFORE INSERT ON wplata
WHEN NEW.rodzaj_zapisu <> 'storno' AND NEW.wyciag_pozycja_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM wplata s WHERE s.wyciag_pozycja_id IS NEW.wyciag_pozycja_id AND s.rodzaj IS NEW.rodzaj AND s.okres IS NEW.okres AND s.osoba_id IS NEW.osoba_id AND s.wyciag_pozycja_id IS NOT NULL AND s.rodzaj_zapisu <> 'storno'
    AND NOT EXISTS (SELECT 1 FROM wplata c WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno'))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
-- rachunek_bankowy
CREATE TRIGGER trg_rachunek_bankowy_usun BEFORE DELETE ON rachunek_bankowy
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
-- kontrahent_sprawdzenie
CREATE TRIGGER trg_kontrahent_sprawdzenie_zmiana BEFORE UPDATE ON kontrahent_sprawdzenie
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.nip IS NOT OLD.nip OR NEW.rachunek_podany IS NOT OLD.rachunek_podany OR NEW.rachunek IS NOT OLD.rachunek OR NEW.na_dzien IS NOT OLD.na_dzien OR NEW.wynik IS NOT OLD.wynik OR NEW.id_zapytania IS NOT OLD.id_zapytania OR NEW.chwila_zapytania IS NOT OLD.chwila_zapytania OR NEW.blad IS NOT OLD.blad OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.kwota_transakcji_gr IS NOT OLD.kwota_transakcji_gr OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kontrahent_sprawdzenie_usun BEFORE DELETE ON kontrahent_sprawdzenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kontrahent_sprawdzenie_podmiana_wstaw BEFORE INSERT ON kontrahent_sprawdzenie
WHEN EXISTS (SELECT 1 FROM kontrahent_sprawdzenie p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kontrahent_sprawdzenie_podmiana_zmiana BEFORE UPDATE ON kontrahent_sprawdzenie
WHEN EXISTS (SELECT 1 FROM kontrahent_sprawdzenie p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- zawiadomienie_zaw_nr
CREATE TRIGGER trg_zawiadomienie_zaw_nr_zmiana BEFORE UPDATE ON zawiadomienie_zaw_nr
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.nip IS NOT OLD.nip OR NEW.rachunek IS NOT OLD.rachunek OR NEW.pierwszy_przelew IS NOT OLD.pierwszy_przelew OR NEW.data_zlozenia IS NOT OLD.data_zlozenia OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_zawiadomienie_zaw_nr_usun BEFORE DELETE ON zawiadomienie_zaw_nr
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_zawiadomienie_zaw_nr_wstaw BEFORE INSERT ON zawiadomienie_zaw_nr
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_zawiadomienie_zaw_nr_podmiana_wstaw BEFORE INSERT ON zawiadomienie_zaw_nr
WHEN EXISTS (SELECT 1 FROM zawiadomienie_zaw_nr p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.koryguje_id IS NOT NULL AND p.zatwierdzono IS NOT NULL AND NEW.koryguje_id IS NOT NULL AND NEW.zatwierdzono IS NOT NULL)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zawiadomienie_zaw_nr_podmiana_zmiana BEFORE UPDATE ON zawiadomienie_zaw_nr
WHEN EXISTS (SELECT 1 FROM zawiadomienie_zaw_nr p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.koryguje_id IS NOT NULL AND p.zatwierdzono IS NOT NULL AND NEW.koryguje_id IS NOT NULL AND NEW.zatwierdzono IS NOT NULL)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- wyciag
CREATE TRIGGER trg_wyciag_zmiana BEFORE UPDATE ON wyciag
WHEN NEW.id IS NOT OLD.id OR NEW.rachunek IS NOT OLD.rachunek OR NEW.format IS NOT OLD.format OR NEW.numer IS NOT OLD.numer OR NEW.waluta IS NOT OLD.waluta OR NEW.saldo_otwarcia_wal IS NOT OLD.saldo_otwarcia_wal OR NEW.saldo_zamkniecia_wal IS NOT OLD.saldo_zamkniecia_wal OR NEW.data_otwarcia IS NOT OLD.data_otwarcia OR NEW.data_zamkniecia IS NOT OLD.data_zamkniecia OR NEW.suma_pliku_wal IS NOT OLD.suma_pliku_wal OR NEW.nazwa_pliku IS NOT OLD.nazwa_pliku OR NEW.plik_id IS NOT OLD.plik_id OR NEW.skrot IS NOT OLD.skrot OR NEW.skrot_poprzedni IS NOT OLD.skrot_poprzedni OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_usun BEFORE DELETE ON wyciag
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wyciag_podmiana_wstaw BEFORE INSERT ON wyciag
WHEN EXISTS (SELECT 1 FROM wyciag p WHERE (p.id = NEW.id OR (p.skrot = NEW.skrot)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_podmiana_zmiana BEFORE UPDATE ON wyciag
WHEN EXISTS (SELECT 1 FROM wyciag p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.skrot = NEW.skrot)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- wyciag_pozycja
CREATE TRIGGER trg_wyciag_pozycja_zmiana BEFORE UPDATE ON wyciag_pozycja
WHEN NEW.id IS NOT OLD.id OR NEW.wyciag_id IS NOT OLD.wyciag_id OR NEW.kolejnosc IS NOT OLD.kolejnosc OR NEW.rachunek IS NOT OLD.rachunek OR NEW.waluta IS NOT OLD.waluta OR NEW.data_waluty IS NOT OLD.data_waluty OR NEW.data_ksiegowania IS NOT OLD.data_ksiegowania OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.saldo_po_wal IS NOT OLD.saldo_po_wal OR NEW.opis IS NOT OLD.opis OR NEW.kontrahent_nazwa IS NOT OLD.kontrahent_nazwa OR NEW.kontrahent_rachunek IS NOT OLD.kontrahent_rachunek OR NEW.referencja IS NOT OLD.referencja OR NEW.skrot IS NOT OLD.skrot OR NEW.skrot_poprzedni IS NOT OLD.skrot_poprzedni OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_usun BEFORE DELETE ON wyciag_pozycja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wyciag_pozycja_podmiana_wstaw BEFORE INSERT ON wyciag_pozycja
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja p WHERE (p.id = NEW.id OR (p.skrot = NEW.skrot)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_podmiana_zmiana BEFORE UPDATE ON wyciag_pozycja
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.skrot = NEW.skrot)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
-- wyciag_rozjazd_decyzja
CREATE TRIGGER trg_wyciag_rozjazd_decyzja_zmiana BEFORE UPDATE ON wyciag_rozjazd_decyzja
WHEN NEW.id IS NOT OLD.id OR NEW.wyciag_id IS NOT OLD.wyciag_id OR NEW.poprzedni_wyciag_id IS NOT OLD.poprzedni_wyciag_id OR NEW.roznica_wal IS NOT OLD.roznica_wal OR NEW.powod IS NOT OLD.powod OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_rozjazd_decyzja_usun BEFORE DELETE ON wyciag_rozjazd_decyzja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wyciag_rozjazd_decyzja_podmiana_wstaw BEFORE INSERT ON wyciag_rozjazd_decyzja
WHEN EXISTS (SELECT 1 FROM wyciag_rozjazd_decyzja p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_rozjazd_decyzja_podmiana_zmiana BEFORE UPDATE ON wyciag_rozjazd_decyzja
WHEN EXISTS (SELECT 1 FROM wyciag_rozjazd_decyzja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_rozjazd_decyzja_cofa BEFORE INSERT ON wyciag_rozjazd_decyzja
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM wyciag_rozjazd_decyzja o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_wyciag_rozjazd_decyzja_czynny BEFORE INSERT ON wyciag_rozjazd_decyzja
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM wyciag_rozjazd_decyzja s WHERE s.wyciag_id IS NEW.wyciag_id AND s.poprzedni_wyciag_id IS NEW.poprzedni_wyciag_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM wyciag_rozjazd_decyzja c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
-- wyciag_pozycja_decyzja
CREATE TRIGGER trg_wyciag_pozycja_decyzja_zmiana BEFORE UPDATE ON wyciag_pozycja_decyzja
WHEN NEW.id IS NOT OLD.id OR NEW.pozycja_id IS NOT OLD.pozycja_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.decyzja IS NOT OLD.decyzja OR NEW.rodzaj_platnosci IS NOT OLD.rodzaj_platnosci OR NEW.okres IS NOT OLD.okres OR NEW.data_wplaty IS NOT OLD.data_wplaty OR NEW.uzasadnienie IS NOT OLD.uzasadnienie OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_decyzja_usun BEFORE DELETE ON wyciag_pozycja_decyzja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wyciag_pozycja_decyzja_podmiana_wstaw BEFORE INSERT ON wyciag_pozycja_decyzja
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja_decyzja p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_decyzja_podmiana_zmiana BEFORE UPDATE ON wyciag_pozycja_decyzja
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja_decyzja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_decyzja_cofa BEFORE INSERT ON wyciag_pozycja_decyzja
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM wyciag_pozycja_decyzja o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_wyciag_pozycja_decyzja_czynny BEFORE INSERT ON wyciag_pozycja_decyzja
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM wyciag_pozycja_decyzja s WHERE s.pozycja_id IS NEW.pozycja_id AND s.rodzaj IS NEW.rodzaj AND s.faktura_sprzedazy_id IS NEW.faktura_sprzedazy_id AND s.faktura_zakupu_id IS NEW.faktura_zakupu_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM wyciag_pozycja_decyzja c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
-- wyciag_pozycja_wplata
CREATE TRIGGER trg_wyciag_pozycja_wplata_zmiana BEFORE UPDATE ON wyciag_pozycja_wplata
WHEN NEW.id IS NOT OLD.id OR NEW.pozycja_id IS NOT OLD.pozycja_id OR NEW.wplata_id IS NOT OLD.wplata_id OR NEW.wplata_utworzona IS NOT OLD.wplata_utworzona OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_wplata_usun BEFORE DELETE ON wyciag_pozycja_wplata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wyciag_pozycja_wplata_podmiana_wstaw BEFORE INSERT ON wyciag_pozycja_wplata
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja_wplata p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_wplata_podmiana_zmiana BEFORE UPDATE ON wyciag_pozycja_wplata
WHEN EXISTS (SELECT 1 FROM wyciag_pozycja_wplata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wyciag_pozycja_wplata_cofa BEFORE INSERT ON wyciag_pozycja_wplata
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM wyciag_pozycja_wplata o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_wyciag_pozycja_wplata_czynny BEFORE INSERT ON wyciag_pozycja_wplata
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM wyciag_pozycja_wplata s WHERE s.wplata_id IS NEW.wplata_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM wyciag_pozycja_wplata c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
-- bank_regula
CREATE TRIGGER trg_bank_regula_usun BEFORE DELETE ON bank_regula
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
