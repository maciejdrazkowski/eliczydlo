-- Dokumenty faktur: komunikaty o awarii KSeF, faktury sprzedaży i zakupu, ich pozycje i historia (krok N05-1-5).
-- Kolumny dołożone do wysylka i zaplata mają wyzwalacze odtworzone z wzorca, bo ADD COLUMN ich nie zmienia.

CREATE TABLE ksef_komunikat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('NIEDOSTEPNOSC','AWARIA','AWARIA_CALKOWITA')),
  zamieszczono TEXT NOT NULL CHECK (date(zamieszczono) IS zamieszczono),  -- pierwszy dzień awarii albo niedostępności
  zakonczono TEXT CHECK (zakonczono IS NULL OR (date(zakonczono) IS zakonczono AND zakonczono >= zamieszczono)), -- NULL = trwa
  zrodlo TEXT NOT NULL CHECK (trim(zrodlo) <> ''),
  cofa_id INTEGER UNIQUE REFERENCES ksef_komunikat (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TABLE faktura_sprzedazy (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  seria TEXT NOT NULL CHECK (seria IN ('FV','FK','ZAL','ROZ')),
  rok INTEGER, nr_w_roku INTEGER, numer TEXT UNIQUE,          -- NULL = szkic
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('VAT','ZAL','ROZ','KOR','KOR_ZAL','KOR_ROZ')),
  typ_korekty INTEGER CHECK (typ_korekty IN (1,2,3)),          -- NULL = nie korekta
  koryguje_id INTEGER REFERENCES faktura_sprzedazy (id), powod_korekty TEXT,
  dzien_przyczyny TEXT CHECK (dzien_przyczyny IS NULL OR date(dzien_przyczyny) IS dzien_przyczyny), -- NULL = nie korekta albo przeniesiona
  wyjatek_potwierdzenia TEXT CHECK (wyjatek_potwierdzenia IN ('BRAK','EKSPORT_ALBO_WDT','POZA_KRAJEM','MEDIA','NIEUDANE_DORECZENIE')), -- NULL jak wyżej
  korekta_omylka INTEGER CHECK (korekta_omylka IN (0,1)),      -- NULL = nie korekta albo przeniesiona
  zastepuje_id INTEGER REFERENCES faktura_sprzedazy (id),      -- NULL = niczego nie zastępuje
  sposob TEXT CHECK (sposob IN ('KSEF','OFFLINE24','NIEDOSTEPNOSC','AWARIA','AWARIA_CALKOWITA','POZA_KSEF')), -- NULL = szkic
  komunikat_id INTEGER REFERENCES ksef_komunikat (id),         -- przyczyna; NULL = nie dotyczy
  wylaczenie TEXT CHECK (wylaczenie IN ('BRAK','BEZ_SIEDZIBY_I_STALEGO_MIEJSCA','STALE_MIEJSCE_NIE_UCZESTNICZY','PROCEDURA_SZCZEGOLNA',
    'NABYWCA_OSOBA_PRYWATNA','ZWOLNIENIE_113A','AUTOSTRADA','BILET','OPLATY_TRASOWE','USLUGI_ZWOLNIONE_WEZSZY_ZAKRES',
    'SAMOFAKTUROWANIE_NABYWCA_BEZ_NIP','SAMOFAKTUROWANIE_SPRZEDAWCA_BEZ_NIP')),  -- NULL = szkic
  dokument_kasowy TEXT CHECK (dokument_kasowy IN ('NIE','FAKTURA_Z_KASY','PARAGON_JAKO_FAKTURA')),  -- NULL = szkic
  srodowisko TEXT CHECK (srodowisko IN ('test','demo','prod')),-- NULL = szkic, poza KSeF albo przeniesiona bez zapisu
  data_wystawienia TEXT CHECK (data_wystawienia IS NULL OR date(data_wystawienia) IS data_wystawienia), -- P_1
  data_sprzedazy TEXT CHECK (data_sprzedazy IS NULL OR date(data_sprzedazy) IS data_sprzedazy),         -- P_6; NULL = okres albo szkic
  okres_od TEXT CHECK (okres_od IS NULL OR date(okres_od) IS okres_od),
  okres_do TEXT CHECK (okres_do IS NULL OR date(okres_do) IS okres_do),
  zaplata_przed_sprzedaza TEXT CHECK (zaplata_przed_sprzedaza IS NULL OR date(zaplata_przed_sprzedaza) IS zaplata_przed_sprzedaza), -- art. 106e ust. 1a; NULL = nie dotyczy
  miejsce_wystawienia TEXT, termin_platnosci TEXT CHECK (termin_platnosci IS NULL OR date(termin_platnosci) IS termin_platnosci),
  sprzedawca_nip TEXT NOT NULL, sprzedawca_nazwa TEXT, sprzedawca_adres TEXT,  -- NULL = przeniesiona, tekst jest w XML
  nabywca_rodzaj_id TEXT NOT NULL CHECK (nabywca_rodzaj_id IN ('nip','vat_ue','nr_id','brak_id')),
  nabywca_numer TEXT, nabywca_kraj TEXT NOT NULL, nabywca_nazwa TEXT, nabywca_adres TEXT,
  nabywca_numer_ex TEXT,                                       -- NULL = nabywca nie ma numeru EX; '' = ma, numeru nie podano
  nabywca_ust4 INTEGER CHECK (nabywca_ust4 IN (0,1)),          -- art. 106gb ust. 4 i uzgodniony inny sposób; NULL = przeniesiona, nie zapisano
  jst INTEGER CHECK (jst IN (0,1)), gv INTEGER CHECK (gv IN (0,1)),  -- NULL = brak odpowiedzi
  waluta TEXT NOT NULL,
  netto_gr INTEGER, vat_gr INTEGER, brutto_gr INTEGER,         -- NULL = szkic albo waluta bez kursu
  netto_wal TEXT, vat_wal TEXT, brutto_wal TEXT,               -- NULL = PLN
  kwota_przed_korekta_gr INTEGER,                              -- P_15ZK; NULL = nie dotyczy
  przychod_gr INTEGER, przychod_pln_gr INTEGER,                -- tylko przeniesione; NULL = nie zapisano
  kurs TEXT, tabela_nbp TEXT, kurs_dzien TEXT,
  kurs_dochodowy TEXT, tabela_dochodowa TEXT, kurs_dochodowy_dzien TEXT,
  rachunek_iban TEXT, rachunek_bank TEXT,
  tryb_vat TEXT NOT NULL CHECK (tryb_vat IN ('vat','zwolniony')), podstawa_zwolnienia TEXT,
  metoda_kasowa INTEGER CHECK (metoda_kasowa IN (0,1)), mpp INTEGER CHECK (mpp IN (0,1)),
  odwrotne_obciazenie INTEGER CHECK (odwrotne_obciazenie IN (0,1)),  -- NULL w trzech = szkic albo nie zapisano
  usluga_budowlana INTEGER NOT NULL CHECK (usluga_budowlana IN (0,1)),
  usluga_art19a_ust3_4 INTEGER CHECK (usluga_art19a_ust3_4 IN (0,1)),   -- usługa okresowa w VAT; NULL = nie zapytano
  usluga_art19a_5pkt4 INTEGER CHECK (usluga_art19a_5pkt4 IN (0,1)),     -- najem, leasing, stała obsługa; dzień VAT; NULL = nie zapytano
  usluga_okresowa INTEGER NOT NULL CHECK (usluga_okresowa IN (0,1)),    -- okres rozliczeniowy w PIT, art. 14 ust. 1e
  usluga_dla_pracodawcy INTEGER CHECK (usluga_dla_pracodawcy IN (0,1)), -- NULL w trzech = nie zapytano
  te_same_czynnosci INTEGER CHECK (te_same_czynnosci IN (0,1)),
  ujeta_na_kasie INTEGER CHECK (ujeta_na_kasie IN (0,1)),
  faktura_do_paragonu INTEGER NOT NULL CHECK (faktura_do_paragonu IN (0,1)),
  posrednik INTEGER NOT NULL CHECK (posrednik IN (0,1)), vat_ue_ostatni TEXT, zwolnienie_sme_kraj TEXT,
  gtu TEXT, tp INTEGER CHECK (tp IN (0,1)),                    -- NULL = nie zapisano
  potwierdzenie_wywozu INTEGER NOT NULL CHECK (potwierdzenie_wywozu IN (0,1)),
  potwierdzono_9a INTEGER NOT NULL CHECK (potwierdzono_9a IN (0,1)),
  weryfikacja_json TEXT, sumy_z_pozycji INTEGER NOT NULL CHECK (sumy_z_pozycji IN (0,1)),
  otrzymano_poza_ksef TEXT CHECK (otrzymano_poza_ksef IS NULL OR date(otrzymano_poza_ksef) IS otrzymano_poza_ksef),
  nr_ksef TEXT UNIQUE, nr_ksef_nadano TEXT,                    -- NULL = brak numeru
  plik_id INTEGER REFERENCES plik (id), kod_ii_url TEXT,       -- NULL = brak
  zatwierdzono TEXT, utworzono TEXT NOT NULL,                  -- zatwierdzono NULL = szkic
  UNIQUE (seria, rok, nr_w_roku),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL)),
  CHECK ((koryguje_id IS NULL) = (typ_korekty IS NULL)),
  CHECK ((koryguje_id IS NOT NULL) = (rodzaj IN ('KOR','KOR_ZAL','KOR_ROZ'))),
  CHECK (koryguje_id IS NOT NULL OR (dzien_przyczyny IS NULL AND wyjatek_potwierdzenia IS NULL AND korekta_omylka IS NULL)),
  CHECK ((okres_od IS NULL) = (okres_do IS NULL)),
  CHECK (sposob IS NULL OR sposob NOT IN ('POZA_KSEF','AWARIA_CALKOWITA') OR nr_ksef IS NULL),
  CHECK ((waluta = 'PLN') = (brutto_wal IS NULL) OR zatwierdzono IS NULL),
  CHECK (zatwierdzono IS NULL OR (sposob IS NOT NULL AND wylaczenie IS NOT NULL AND dokument_kasowy IS NOT NULL)),
  CHECK (zatwierdzono IS NULL OR (rok IS NOT NULL AND nr_w_roku IS NOT NULL AND numer IS NOT NULL AND data_wystawienia IS NOT NULL))
) STRICT;

CREATE TABLE faktura_sprzedazy_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, faktura_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
  czesc TEXT NOT NULL CHECK (czesc IN ('pozycja','stan_przed','zamowienie','zamowienie_przed','suma')),
  lp INTEGER NOT NULL,                                         -- w każdej części od 1, także w 'suma'
  nazwa TEXT, jm TEXT, ilosc TEXT, cena_wal TEXT,              -- NULL w wierszu 'suma'; cena w walucie dokumentu, także PLN
  stawka TEXT NOT NULL, netto_gr INTEGER, vat_gr INTEGER, brutto_gr INTEGER, netto_wal TEXT, vat_wal TEXT, brutto_wal TEXT,
  zalacznik_15 INTEGER NOT NULL CHECK (zalacznik_15 IN (0,1)),
  oss_rodzaj TEXT CHECK (oss_rodzaj IN ('wsto','tbe','poza_oss','ioss','ioss_akcyza')), oss_stawka TEXT, oss_zrodlo TEXT,
  utworzono TEXT NOT NULL, UNIQUE (faktura_id, czesc, lp)) STRICT;
CREATE UNIQUE INDEX uq_faktura_pozycja_suma ON faktura_sprzedazy_pozycja (faktura_id, stawka) WHERE czesc = 'suma';

CREATE TABLE faktura_zakupu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('ksef','poza_ksef')), nr_ksef TEXT UNIQUE,   -- NULL = brak numeru
  srodowisko TEXT CHECK (srodowisko IN ('test','demo','prod')),   -- NULL = poza KSeF albo przeniesiona
  numer TEXT NOT NULL, rodzaj TEXT CHECK (rodzaj IN ('VAT','ZAL','ROZ','KOR','KOR_ZAL','KOR_ROZ','UPR')), -- NULL = nieznany
  koryguje_id INTEGER REFERENCES faktura_zakupu (id), powod_korekty TEXT,
  kurs_pierwotny TEXT,                             -- kurs faktury korygowanej, gdy jej nie ma w programie
  sprzedawca_identyfikator TEXT, sprzedawca_kraj TEXT NOT NULL, sprzedawca_nazwa TEXT, sprzedawca_adres TEXT, nabywca_nip TEXT,
  data_wystawienia TEXT NOT NULL CHECK (date(data_wystawienia) IS data_wystawienia),
  data_wykonania TEXT, data_obowiazku TEXT, data_przyjecia TEXT, nadano TEXT, trwaly_zapis TEXT,
  termin_platnosci TEXT CHECK (termin_platnosci IS NULL OR date(termin_platnosci) IS termin_platnosci),  -- NULL = nie podano
  adnotacja_mpp INTEGER CHECK (adnotacja_mpp IN (0,1)),                                                -- NULL = nie podano
  waluta TEXT NOT NULL, netto_gr INTEGER, vat_gr INTEGER, brutto_gr INTEGER, netto_wal TEXT, vat_wal TEXT, brutto_wal TEXT,
  kurs_vat TEXT, tabela_vat TEXT, netto_vat_gr INTEGER,
  vat_obcy_gr INTEGER, vat_obcy_do_kosztow INTEGER CHECK (vat_obcy_do_kosztow IN (0,1)), podatek_import_gr INTEGER,
  usluga_zwolniona INTEGER CHECK (usluga_zwolniona IN (0,1)),
  prawo_do_odliczenia_importu TEXT CHECK (prawo_do_odliczenia_importu IN ('pelne','czesciowe','brak')), proporcja_importu TEXT,
  art17_dostawa INTEGER CHECK (art17_dostawa IN (0,1)), art17_stawka TEXT,
  srodek_trwaly_bez_rejestru INTEGER NOT NULL CHECK (srodek_trwaly_bez_rejestru IN (0,1)),
  data_zaplaty_deklarowana TEXT, tryb_wystawienia TEXT,          -- 'Online' albo 'Offline' z metadanych KSeF; NULL = nieznany
  sha256 TEXT, stan_xsd TEXT CHECK (stan_xsd IN ('ok','blad')), bledy_xsd TEXT,        -- NULL = nie sprawdzano
  plik_id INTEGER REFERENCES plik (id), zbiorcze_sprawdzono TEXT,
  anulowano TEXT, powod_anulowania TEXT, zatwierdzono TEXT, utworzono TEXT NOT NULL,
  CHECK (zrodlo <> 'ksef' OR nr_ksef IS NOT NULL),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL)), CHECK ((anulowano IS NULL) = (powod_anulowania IS NULL))) STRICT;

CREATE TABLE ksef_identyfikator_zbiorczy (
  id INTEGER PRIMARY KEY AUTOINCREMENT, identyfikator TEXT NOT NULL CHECK (length(identyfikator) = 35),
  nr_ksef TEXT NOT NULL, utworzono TEXT NOT NULL, UNIQUE (identyfikator, nr_ksef)) STRICT;

CREATE TABLE faktura_historyczna (
  id INTEGER PRIMARY KEY AUTOINCREMENT, numer TEXT NOT NULL, rok INTEGER NOT NULL,
  data_wystawienia TEXT NOT NULL CHECK (date(data_wystawienia) IS data_wystawienia), data_sprzedazy TEXT, termin_platnosci TEXT,
  sprzedawca_nip TEXT NOT NULL, nabywca_nip TEXT, nabywca_identyfikator TEXT, nabywca_nazwa TEXT NOT NULL, nabywca_adres TEXT,
  klucz_nabywcy TEXT GENERATED ALWAYS AS (COALESCE(nabywca_nip, nabywca_identyfikator || '|' || nabywca_nazwa)) STORED,  -- NIP, a bez NIP identyfikator z nazwą. Wyliczane, bo unikat z wyrażeniem nie ma opisu w klasy.py
  waluta TEXT NOT NULL, netto_gr INTEGER NOT NULL, vat_gr INTEGER NOT NULL, brutto_gr INTEGER NOT NULL,
  plik_id INTEGER REFERENCES plik (id), sha256 TEXT NOT NULL UNIQUE, utworzono TEXT NOT NULL,
  CHECK (nabywca_nip IS NOT NULL OR nabywca_identyfikator IS NOT NULL)) STRICT;
CREATE UNIQUE INDEX uq_faktura_historyczna ON faktura_historyczna (numer, klucz_nabywcy, data_wystawienia);

ALTER TABLE wysylka ADD COLUMN faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id)
  CHECK (faktura_sprzedazy_id IS NULL OR deklaracja_id IS NULL);
CREATE UNIQUE INDEX uq_wysylka_otwarta_faktura ON wysylka (faktura_sprzedazy_id)
  WHERE faktura_sprzedazy_id IS NOT NULL AND zakonczono IS NULL;

ALTER TABLE zaplata ADD COLUMN faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id);
ALTER TABLE zaplata ADD COLUMN faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id)
  CHECK ((faktura_sprzedazy_id IS NULL) <> (faktura_zakupu_id IS NULL));

-- Wyzwalacze wysylka i zaplata: ADD COLUMN ich nie zmienia, więc stare zdejmuje się i wkleja nowe z wzorca.
DROP TRIGGER trg_wysylka_dopinane_komunikat;
DROP TRIGGER trg_wysylka_dopinane_numer_referencyjny;
DROP TRIGGER trg_wysylka_dopinane_upo_numer;
DROP TRIGGER trg_wysylka_dopinane_upo_plik_id;
DROP TRIGGER trg_wysylka_dopinane_wynik;
DROP TRIGGER trg_wysylka_dopinane_wyslano;
DROP TRIGGER trg_wysylka_dopinane_zakonczono;
DROP TRIGGER trg_wysylka_podmiana_wstaw;
DROP TRIGGER trg_wysylka_podmiana_zmiana;
DROP TRIGGER trg_wysylka_usun;
DROP TRIGGER trg_wysylka_zmiana;
DROP TRIGGER trg_zaplata_dopinane_podzielona;
DROP TRIGGER trg_zaplata_podmiana_wstaw;
DROP TRIGGER trg_zaplata_podmiana_zmiana;
DROP TRIGGER trg_zaplata_storno;
DROP TRIGGER trg_zaplata_usun;
DROP TRIGGER trg_zaplata_zmiana;

-- ksef_komunikat
CREATE TRIGGER trg_ksef_komunikat_dopinane_zakonczono BEFORE UPDATE OF zakonczono ON ksef_komunikat
WHEN OLD.zakonczono IS NOT NULL AND NEW.zakonczono IS NOT OLD.zakonczono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ksef_komunikat_zmiana BEFORE UPDATE ON ksef_komunikat
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.zamieszczono IS NOT OLD.zamieszczono OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ksef_komunikat_usun BEFORE DELETE ON ksef_komunikat
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ksef_komunikat_podmiana_wstaw BEFORE INSERT ON ksef_komunikat
WHEN EXISTS (SELECT 1 FROM ksef_komunikat p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ksef_komunikat_podmiana_zmiana BEFORE UPDATE ON ksef_komunikat
WHEN EXISTS (SELECT 1 FROM ksef_komunikat p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ksef_komunikat_cofa BEFORE INSERT ON ksef_komunikat
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM ksef_komunikat o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_ksef_komunikat_czynny BEFORE INSERT ON ksef_komunikat
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM ksef_komunikat s WHERE s.rodzaj IS NEW.rodzaj AND s.zamieszczono IS NEW.zamieszczono AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM ksef_komunikat c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- faktura_sprzedazy
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_nr_ksef BEFORE UPDATE OF nr_ksef ON faktura_sprzedazy
WHEN OLD.nr_ksef IS NOT NULL AND NEW.nr_ksef IS NOT OLD.nr_ksef
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_nr_ksef_nadano BEFORE UPDATE OF nr_ksef_nadano ON faktura_sprzedazy
WHEN OLD.nr_ksef_nadano IS NOT NULL AND NEW.nr_ksef_nadano IS NOT OLD.nr_ksef_nadano
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_otrzymano_poza_ksef BEFORE UPDATE OF otrzymano_poza_ksef ON faktura_sprzedazy
WHEN OLD.otrzymano_poza_ksef IS NOT NULL AND NEW.otrzymano_poza_ksef IS NOT OLD.otrzymano_poza_ksef
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_kod_ii_url BEFORE UPDATE OF kod_ii_url ON faktura_sprzedazy
WHEN OLD.kod_ii_url IS NOT NULL AND NEW.kod_ii_url IS NOT OLD.kod_ii_url
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_usluga_dla_pracodawcy BEFORE UPDATE OF usluga_dla_pracodawcy ON faktura_sprzedazy
WHEN OLD.usluga_dla_pracodawcy IS NOT NULL AND NEW.usluga_dla_pracodawcy IS NOT OLD.usluga_dla_pracodawcy
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_te_same_czynnosci BEFORE UPDATE OF te_same_czynnosci ON faktura_sprzedazy
WHEN OLD.te_same_czynnosci IS NOT NULL AND NEW.te_same_czynnosci IS NOT OLD.te_same_czynnosci
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_ujeta_na_kasie BEFORE UPDATE OF ujeta_na_kasie ON faktura_sprzedazy
WHEN OLD.ujeta_na_kasie IS NOT NULL AND NEW.ujeta_na_kasie IS NOT OLD.ujeta_na_kasie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_gtu BEFORE UPDATE OF gtu ON faktura_sprzedazy
WHEN OLD.gtu IS NOT NULL AND NEW.gtu IS NOT OLD.gtu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_dopinane_tp BEFORE UPDATE OF tp ON faktura_sprzedazy
WHEN OLD.tp IS NOT NULL AND NEW.tp IS NOT OLD.tp
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_zmiana BEFORE UPDATE ON faktura_sprzedazy
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.seria IS NOT OLD.seria OR NEW.rok IS NOT OLD.rok OR NEW.nr_w_roku IS NOT OLD.nr_w_roku OR NEW.numer IS NOT OLD.numer OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.typ_korekty IS NOT OLD.typ_korekty OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.dzien_przyczyny IS NOT OLD.dzien_przyczyny OR NEW.wyjatek_potwierdzenia IS NOT OLD.wyjatek_potwierdzenia OR NEW.korekta_omylka IS NOT OLD.korekta_omylka OR NEW.zastepuje_id IS NOT OLD.zastepuje_id OR NEW.sposob IS NOT OLD.sposob OR NEW.komunikat_id IS NOT OLD.komunikat_id OR NEW.wylaczenie IS NOT OLD.wylaczenie OR NEW.dokument_kasowy IS NOT OLD.dokument_kasowy OR NEW.srodowisko IS NOT OLD.srodowisko OR NEW.data_wystawienia IS NOT OLD.data_wystawienia OR NEW.data_sprzedazy IS NOT OLD.data_sprzedazy OR NEW.okres_od IS NOT OLD.okres_od OR NEW.okres_do IS NOT OLD.okres_do OR NEW.zaplata_przed_sprzedaza IS NOT OLD.zaplata_przed_sprzedaza OR NEW.miejsce_wystawienia IS NOT OLD.miejsce_wystawienia OR NEW.termin_platnosci IS NOT OLD.termin_platnosci OR NEW.sprzedawca_nip IS NOT OLD.sprzedawca_nip OR NEW.sprzedawca_nazwa IS NOT OLD.sprzedawca_nazwa OR NEW.sprzedawca_adres IS NOT OLD.sprzedawca_adres OR NEW.nabywca_rodzaj_id IS NOT OLD.nabywca_rodzaj_id OR NEW.nabywca_numer IS NOT OLD.nabywca_numer OR NEW.nabywca_kraj IS NOT OLD.nabywca_kraj OR NEW.nabywca_nazwa IS NOT OLD.nabywca_nazwa OR NEW.nabywca_adres IS NOT OLD.nabywca_adres OR NEW.nabywca_numer_ex IS NOT OLD.nabywca_numer_ex OR NEW.nabywca_ust4 IS NOT OLD.nabywca_ust4 OR NEW.jst IS NOT OLD.jst OR NEW.gv IS NOT OLD.gv OR NEW.waluta IS NOT OLD.waluta OR NEW.netto_gr IS NOT OLD.netto_gr OR NEW.vat_gr IS NOT OLD.vat_gr OR NEW.brutto_gr IS NOT OLD.brutto_gr OR NEW.netto_wal IS NOT OLD.netto_wal OR NEW.vat_wal IS NOT OLD.vat_wal OR NEW.brutto_wal IS NOT OLD.brutto_wal OR NEW.kwota_przed_korekta_gr IS NOT OLD.kwota_przed_korekta_gr OR NEW.przychod_gr IS NOT OLD.przychod_gr OR NEW.przychod_pln_gr IS NOT OLD.przychod_pln_gr OR NEW.kurs IS NOT OLD.kurs OR NEW.tabela_nbp IS NOT OLD.tabela_nbp OR NEW.kurs_dzien IS NOT OLD.kurs_dzien OR NEW.kurs_dochodowy IS NOT OLD.kurs_dochodowy OR NEW.tabela_dochodowa IS NOT OLD.tabela_dochodowa OR NEW.kurs_dochodowy_dzien IS NOT OLD.kurs_dochodowy_dzien OR NEW.rachunek_iban IS NOT OLD.rachunek_iban OR NEW.rachunek_bank IS NOT OLD.rachunek_bank OR NEW.tryb_vat IS NOT OLD.tryb_vat OR NEW.podstawa_zwolnienia IS NOT OLD.podstawa_zwolnienia OR NEW.metoda_kasowa IS NOT OLD.metoda_kasowa OR NEW.mpp IS NOT OLD.mpp OR NEW.odwrotne_obciazenie IS NOT OLD.odwrotne_obciazenie OR NEW.usluga_budowlana IS NOT OLD.usluga_budowlana OR NEW.usluga_art19a_ust3_4 IS NOT OLD.usluga_art19a_ust3_4 OR NEW.usluga_art19a_5pkt4 IS NOT OLD.usluga_art19a_5pkt4 OR NEW.usluga_okresowa IS NOT OLD.usluga_okresowa OR NEW.faktura_do_paragonu IS NOT OLD.faktura_do_paragonu OR NEW.posrednik IS NOT OLD.posrednik OR NEW.vat_ue_ostatni IS NOT OLD.vat_ue_ostatni OR NEW.zwolnienie_sme_kraj IS NOT OLD.zwolnienie_sme_kraj OR NEW.potwierdzenie_wywozu IS NOT OLD.potwierdzenie_wywozu OR NEW.potwierdzono_9a IS NOT OLD.potwierdzono_9a OR NEW.weryfikacja_json IS NOT OLD.weryfikacja_json OR NEW.sumy_z_pozycji IS NOT OLD.sumy_z_pozycji OR NEW.plik_id IS NOT OLD.plik_id OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_usun BEFORE DELETE ON faktura_sprzedazy
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_wstaw BEFORE INSERT ON faktura_sprzedazy
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_pozycja_wstaw BEFORE INSERT ON faktura_sprzedazy_pozycja
WHEN EXISTS (SELECT 1 FROM faktura_sprzedazy h WHERE h.id = NEW.faktura_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_pozycja_zmiana BEFORE UPDATE ON faktura_sprzedazy_pozycja
WHEN EXISTS (SELECT 1 FROM faktura_sprzedazy h WHERE h.id = OLD.faktura_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM faktura_sprzedazy h WHERE h.id = NEW.faktura_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_pozycja_usun BEFORE DELETE ON faktura_sprzedazy_pozycja
WHEN EXISTS (SELECT 1 FROM faktura_sprzedazy h WHERE h.id = OLD.faktura_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_pusty BEFORE UPDATE OF zatwierdzono ON faktura_sprzedazy
WHEN NEW.zatwierdzono IS NOT NULL AND NOT EXISTS (SELECT 1 FROM faktura_sprzedazy_pozycja x WHERE x.faktura_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_pusty|Zapisu bez pozycji nie zatwierdza się.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_podmiana_wstaw BEFORE INSERT ON faktura_sprzedazy
WHEN EXISTS (SELECT 1 FROM faktura_sprzedazy p WHERE (p.id = NEW.id OR (p.seria = NEW.seria AND p.rok = NEW.rok AND p.nr_w_roku = NEW.nr_w_roku) OR (p.numer = NEW.numer) OR (p.nr_ksef = NEW.nr_ksef)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_sprzedazy_podmiana_zmiana BEFORE UPDATE ON faktura_sprzedazy
WHEN EXISTS (SELECT 1 FROM faktura_sprzedazy p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.seria = NEW.seria AND p.rok = NEW.rok AND p.nr_w_roku = NEW.nr_w_roku) OR (p.numer = NEW.numer) OR (p.nr_ksef = NEW.nr_ksef)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- faktura_zakupu
CREATE TRIGGER trg_faktura_zakupu_dopinane_nr_ksef BEFORE UPDATE OF nr_ksef ON faktura_zakupu
WHEN OLD.nr_ksef IS NOT NULL AND NEW.nr_ksef IS NOT OLD.nr_ksef
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_nadano BEFORE UPDATE OF nadano ON faktura_zakupu
WHEN OLD.nadano IS NOT NULL AND NEW.nadano IS NOT OLD.nadano
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_trwaly_zapis BEFORE UPDATE OF trwaly_zapis ON faktura_zakupu
WHEN OLD.trwaly_zapis IS NOT NULL AND NEW.trwaly_zapis IS NOT OLD.trwaly_zapis
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_sha256 BEFORE UPDATE OF sha256 ON faktura_zakupu
WHEN OLD.sha256 IS NOT NULL AND NEW.sha256 IS NOT OLD.sha256
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_plik_id BEFORE UPDATE OF plik_id ON faktura_zakupu
WHEN OLD.plik_id IS NOT NULL AND NEW.plik_id IS NOT OLD.plik_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_stan_xsd BEFORE UPDATE OF stan_xsd ON faktura_zakupu
WHEN OLD.stan_xsd IS NOT NULL AND NEW.stan_xsd IS NOT OLD.stan_xsd
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_bledy_xsd BEFORE UPDATE OF bledy_xsd ON faktura_zakupu
WHEN OLD.bledy_xsd IS NOT NULL AND NEW.bledy_xsd IS NOT OLD.bledy_xsd
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_zbiorcze_sprawdzono BEFORE UPDATE OF zbiorcze_sprawdzono ON faktura_zakupu
WHEN OLD.zbiorcze_sprawdzono IS NOT NULL AND NEW.zbiorcze_sprawdzono IS NOT OLD.zbiorcze_sprawdzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_anulowano BEFORE UPDATE OF anulowano ON faktura_zakupu
WHEN OLD.anulowano IS NOT NULL AND NEW.anulowano IS NOT OLD.anulowano
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_dopinane_powod_anulowania BEFORE UPDATE OF powod_anulowania ON faktura_zakupu
WHEN OLD.powod_anulowania IS NOT NULL AND NEW.powod_anulowania IS NOT OLD.powod_anulowania
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_faktura_zakupu_zmiana BEFORE UPDATE ON faktura_zakupu
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.srodowisko IS NOT OLD.srodowisko OR NEW.numer IS NOT OLD.numer OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.kurs_pierwotny IS NOT OLD.kurs_pierwotny OR NEW.sprzedawca_identyfikator IS NOT OLD.sprzedawca_identyfikator OR NEW.sprzedawca_kraj IS NOT OLD.sprzedawca_kraj OR NEW.sprzedawca_nazwa IS NOT OLD.sprzedawca_nazwa OR NEW.sprzedawca_adres IS NOT OLD.sprzedawca_adres OR NEW.nabywca_nip IS NOT OLD.nabywca_nip OR NEW.data_wystawienia IS NOT OLD.data_wystawienia OR NEW.data_wykonania IS NOT OLD.data_wykonania OR NEW.data_obowiazku IS NOT OLD.data_obowiazku OR NEW.data_przyjecia IS NOT OLD.data_przyjecia OR NEW.termin_platnosci IS NOT OLD.termin_platnosci OR NEW.adnotacja_mpp IS NOT OLD.adnotacja_mpp OR NEW.waluta IS NOT OLD.waluta OR NEW.netto_gr IS NOT OLD.netto_gr OR NEW.vat_gr IS NOT OLD.vat_gr OR NEW.brutto_gr IS NOT OLD.brutto_gr OR NEW.netto_wal IS NOT OLD.netto_wal OR NEW.vat_wal IS NOT OLD.vat_wal OR NEW.brutto_wal IS NOT OLD.brutto_wal OR NEW.kurs_vat IS NOT OLD.kurs_vat OR NEW.tabela_vat IS NOT OLD.tabela_vat OR NEW.netto_vat_gr IS NOT OLD.netto_vat_gr OR NEW.vat_obcy_gr IS NOT OLD.vat_obcy_gr OR NEW.vat_obcy_do_kosztow IS NOT OLD.vat_obcy_do_kosztow OR NEW.podatek_import_gr IS NOT OLD.podatek_import_gr OR NEW.usluga_zwolniona IS NOT OLD.usluga_zwolniona OR NEW.prawo_do_odliczenia_importu IS NOT OLD.prawo_do_odliczenia_importu OR NEW.proporcja_importu IS NOT OLD.proporcja_importu OR NEW.art17_dostawa IS NOT OLD.art17_dostawa OR NEW.art17_stawka IS NOT OLD.art17_stawka OR NEW.srodek_trwaly_bez_rejestru IS NOT OLD.srodek_trwaly_bez_rejestru OR NEW.data_zaplaty_deklarowana IS NOT OLD.data_zaplaty_deklarowana OR NEW.tryb_wystawienia IS NOT OLD.tryb_wystawienia OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_faktura_zakupu_usun BEFORE DELETE ON faktura_zakupu
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_faktura_zakupu_wstaw BEFORE INSERT ON faktura_zakupu
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_faktura_zakupu_podmiana_wstaw BEFORE INSERT ON faktura_zakupu
WHEN EXISTS (SELECT 1 FROM faktura_zakupu p WHERE (p.id = NEW.id OR (p.nr_ksef = NEW.nr_ksef)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_zakupu_podmiana_zmiana BEFORE UPDATE ON faktura_zakupu
WHEN EXISTS (SELECT 1 FROM faktura_zakupu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.nr_ksef = NEW.nr_ksef)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- ksef_identyfikator_zbiorczy
CREATE TRIGGER trg_ksef_identyfikator_zbiorczy_zmiana BEFORE UPDATE ON ksef_identyfikator_zbiorczy
WHEN NEW.id IS NOT OLD.id OR NEW.identyfikator IS NOT OLD.identyfikator OR NEW.nr_ksef IS NOT OLD.nr_ksef OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ksef_identyfikator_zbiorczy_usun BEFORE DELETE ON ksef_identyfikator_zbiorczy
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ksef_identyfikator_zbiorczy_podmiana_wstaw BEFORE INSERT ON ksef_identyfikator_zbiorczy
WHEN EXISTS (SELECT 1 FROM ksef_identyfikator_zbiorczy p WHERE (p.id = NEW.id OR (p.identyfikator = NEW.identyfikator AND p.nr_ksef = NEW.nr_ksef)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ksef_identyfikator_zbiorczy_podmiana_zmiana BEFORE UPDATE ON ksef_identyfikator_zbiorczy
WHEN EXISTS (SELECT 1 FROM ksef_identyfikator_zbiorczy p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.identyfikator = NEW.identyfikator AND p.nr_ksef = NEW.nr_ksef)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- faktura_historyczna
CREATE TRIGGER trg_faktura_historyczna_zmiana BEFORE UPDATE ON faktura_historyczna
WHEN NEW.id IS NOT OLD.id OR NEW.numer IS NOT OLD.numer OR NEW.rok IS NOT OLD.rok OR NEW.data_wystawienia IS NOT OLD.data_wystawienia OR NEW.data_sprzedazy IS NOT OLD.data_sprzedazy OR NEW.termin_platnosci IS NOT OLD.termin_platnosci OR NEW.sprzedawca_nip IS NOT OLD.sprzedawca_nip OR NEW.nabywca_nip IS NOT OLD.nabywca_nip OR NEW.nabywca_identyfikator IS NOT OLD.nabywca_identyfikator OR NEW.nabywca_nazwa IS NOT OLD.nabywca_nazwa OR NEW.nabywca_adres IS NOT OLD.nabywca_adres OR NEW.waluta IS NOT OLD.waluta OR NEW.netto_gr IS NOT OLD.netto_gr OR NEW.vat_gr IS NOT OLD.vat_gr OR NEW.brutto_gr IS NOT OLD.brutto_gr OR NEW.plik_id IS NOT OLD.plik_id OR NEW.sha256 IS NOT OLD.sha256 OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_historyczna_usun BEFORE DELETE ON faktura_historyczna
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_faktura_historyczna_podmiana_wstaw BEFORE INSERT ON faktura_historyczna
WHEN EXISTS (SELECT 1 FROM faktura_historyczna p WHERE (p.id = NEW.id OR (p.sha256 = NEW.sha256) OR (p.numer = NEW.numer AND p.klucz_nabywcy = NEW.klucz_nabywcy AND p.data_wystawienia = NEW.data_wystawienia)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_historyczna_podmiana_zmiana BEFORE UPDATE ON faktura_historyczna
WHEN EXISTS (SELECT 1 FROM faktura_historyczna p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.sha256 = NEW.sha256) OR (p.numer = NEW.numer AND p.klucz_nabywcy = NEW.klucz_nabywcy AND p.data_wystawienia = NEW.data_wystawienia)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- wysylka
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
WHEN NEW.id IS NOT OLD.id OR NEW.id_polecenia IS NOT OLD.id_polecenia OR NEW.kanal IS NOT OLD.kanal OR NEW.srodowisko IS NOT OLD.srodowisko OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.odbiorcy IS NOT OLD.odbiorcy OR NEW.tryb_autoryzacji IS NOT OLD.tryb_autoryzacji OR NEW.deklaracja_id IS NOT OLD.deklaracja_id OR NEW.plik_id IS NOT OLD.plik_id OR NEW.w_tym_do_zaplaty_gr IS NOT OLD.w_tym_do_zaplaty_gr OR NEW.rozpoczeto IS NOT OLD.rozpoczeto OR NEW.utworzono IS NOT OLD.utworzono OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wysylka_usun BEFORE DELETE ON wysylka
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wysylka_podmiana_wstaw BEFORE INSERT ON wysylka
WHEN EXISTS (SELECT 1 FROM wysylka p WHERE (p.id = NEW.id OR (p.id_polecenia = NEW.id_polecenia) OR (p.deklaracja_id = NEW.deklaracja_id AND p.deklaracja_id IS NOT NULL AND p.zakonczono IS NULL AND NEW.deklaracja_id IS NOT NULL AND NEW.zakonczono IS NULL) OR (p.faktura_sprzedazy_id = NEW.faktura_sprzedazy_id AND p.faktura_sprzedazy_id IS NOT NULL AND p.zakonczono IS NULL AND NEW.faktura_sprzedazy_id IS NOT NULL AND NEW.zakonczono IS NULL)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wysylka_podmiana_zmiana BEFORE UPDATE ON wysylka
WHEN EXISTS (SELECT 1 FROM wysylka p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.id_polecenia = NEW.id_polecenia) OR (p.deklaracja_id = NEW.deklaracja_id AND p.deklaracja_id IS NOT NULL AND p.zakonczono IS NULL AND NEW.deklaracja_id IS NOT NULL AND NEW.zakonczono IS NULL) OR (p.faktura_sprzedazy_id = NEW.faktura_sprzedazy_id AND p.faktura_sprzedazy_id IS NOT NULL AND p.zakonczono IS NULL AND NEW.faktura_sprzedazy_id IS NOT NULL AND NEW.zakonczono IS NULL)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- zaplata
CREATE TRIGGER trg_zaplata_dopinane_podzielona BEFORE UPDATE OF podzielona ON zaplata
WHEN OLD.podzielona IS NOT NULL AND NEW.podzielona IS NOT OLD.podzielona
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_zaplata_zmiana BEFORE UPDATE ON zaplata
WHEN NEW.id IS NOT OLD.id OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.sposob IS NOT OLD.sposob OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id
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
