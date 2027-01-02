-- Środki trwałe w ewidencji KPiR: kartoteka, stawki, ulepszenia, odpisy, składnik używany ponad rok
-- i różnice kursowe. Kwoty są w groszach, stawki tekstem z kropką, tak/nie jako 0 albo 1.
-- Kartoteka i decyzje tworzy moduł kpir, a wyzwalacze są wynikiem wyzwalacze() z opisów w klasy.py.
CREATE TABLE srodek_trwaly (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  numer_inwentarzowy TEXT,                 -- NULL = bez numeru; podany numer jest unikalny
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('srodek_trwaly','wnip')),
  rodzaj_wnip TEXT CHECK (rodzaj_wnip IN ('oprogramowanie_prawa_autorskie','filmy_emisja','prace_rozwojowe','wartosc_firmy','spoldzielcze_lokal_uzytkowy','pozostale')),
  sposob_powstania_firmy TEXT CHECK (sposob_powstania_firmy IN ('kupno','odplatne_korzystanie_odpisy_korzystajacego','przeniesienie_z_ue_opodatkowane','inny')),
  symbol_kst TEXT,
  kod_wykazu TEXT,                         -- NULL = stawka nie pochodzi z Wykazu
  samochod_osobowy INTEGER CHECK (samochod_osobowy IN (0,1)),   -- NULL = stary program tego nie zapisał
  kategoria_samochodu TEXT CHECK (kategoria_samochodu IN ('elektryczny_wodorowy','niskoemisyjny','pozostaly')),
  oddawany_w_najem INTEGER CHECK (oddawany_w_najem IN (0,1)),   -- NULL = nie zapytano
  wlasny_lub_uprawniony INTEGER NOT NULL CHECK (wlasny_lub_uprawniony IN (0,1)),
  kompletny INTEGER NOT NULL CHECK (kompletny IN (0,1)),
  zrodlo_kapitalowe INTEGER CHECK (zrodlo_kapitalowe IN (0,1)),  -- wymagane tylko w spółce z o.o.
  sposob_nabycia TEXT CHECK (sposob_nabycia IN ('kupno','czesciowo_odplatne','wytworzenie','spadek_darowizna','wklad','likwidacja_spolki','kontynuacja','lokal_spoldzielczy','wycena')),
  data_nabycia TEXT CHECK (date(data_nabycia) IS data_nabycia),
  data_przyjecia TEXT NOT NULL CHECK (date(data_przyjecia) IS data_przyjecia),          -- dzień oddania do używania
  data_wprowadzenia TEXT NOT NULL CHECK (date(data_wprowadzenia) IS data_wprowadzenia), -- dzień wpisu do ewidencji
  dokument TEXT,
  rodzaj_dokumentu TEXT,
  wartosc_poczatkowa_gr INTEGER NOT NULL CHECK (wartosc_poczatkowa_gr > 0),
  metoda TEXT NOT NULL CHECK (metoda IN ('liniowa','indywidualna','jednorazowa_do_progu')),
  rodzaj_stawki TEXT CHECK (rodzaj_stawki IN ('wykaz','obnizona','indywidualna','wnip','bez_odpisow')),  -- NULL = stary program tego nie zapisał
  stawka TEXT NOT NULL,                    -- roczna, ułamek, z dnia przyjęcia i bez współczynnika
  wspolczynnik TEXT NOT NULL,              -- 1 = brak podwyższenia
  rytm TEXT NOT NULL CHECK (rytm IN ('miesieczny','kwartalny','roczny')),
  sezon_od INTEGER,
  sezon_do INTEGER,
  podzial_sezonu TEXT CHECK (podzial_sezonu IN ('miesiace_sezonu','dwanascie')),
  uzywany_ulepszony INTEGER CHECK (uzywany_ulepszony IN (0,1)),
  odpisy_przed_gr INTEGER NOT NULL CHECK (odpisy_przed_gr >= 0),   -- wszystkie podatkowe odpisy sprzed programu
  odpisy_przed_do TEXT CHECK (date(odpisy_przed_do) IS odpisy_przed_do),  -- ostatni dzień tych odpisów
  odpisy_przed_bilansowe_gr INTEGER,       -- NULL = nie podano, nigdy zero
  czesc_sfinansowana_gr INTEGER NOT NULL,  -- 0 = brak dofinansowania
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  z_dawnej_ewidencji INTEGER NOT NULL CHECK (z_dawnej_ewidencji IN (0,1)),
  opis TEXT,
  lokalizacja TEXT,
  miejsce_uzytkowania TEXT,
  osoba_odpowiedzialna TEXT,
  stan_techniczny TEXT,
  numer_rejestracyjny TEXT,
  numer_vin TEXT,
  emisja_co2 INTEGER,
  naped TEXT,
  wydatki_nabycia_gr INTEGER,              -- NULL = nie dotyczy; czyta je przeniesienie i wykaz 3z3
  potwierdzenie_placowki TEXT,             -- NULL = nie dotyczy; czyta je przeniesienie i wykaz 3z3
  wycofano TEXT,                           -- NULL = czynny; cofnięcie kartoteki zostawia wiersz
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj = 'wnip') = (rodzaj_wnip IS NOT NULL)),
  CHECK ((rodzaj_wnip IS 'wartosc_firmy') = (sposob_powstania_firmy IS NOT NULL)),
  CHECK ((sezon_od IS NULL) = (sezon_do IS NULL) AND (sezon_od IS NULL) = (podzial_sezonu IS NULL)),
  CHECK (sezon_od IS NULL OR (sezon_od BETWEEN 1 AND 12 AND sezon_do BETWEEN 1 AND 12)),
  CHECK ((odpisy_przed_gr = 0) OR (odpisy_przed_do IS NOT NULL)),
  CHECK (odpisy_przed_gr <= wartosc_poczatkowa_gr)
) STRICT;
CREATE UNIQUE INDEX uq_srodek_numer ON srodek_trwaly (numer_inwentarzowy) WHERE numer_inwentarzowy IS NOT NULL;

-- Stawka obowiązuje od pierwszego dnia miesiąca. Czynna jest jedna na środek i miesiąc, cofnięcie to osobny wiersz.
CREATE TABLE srodek_trwaly_stawka (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  od TEXT NOT NULL CHECK (date(od) IS od AND substr(od, 9, 2) = '01'),
  stawka TEXT NOT NULL,
  wspolczynnik TEXT NOT NULL,
  podwyzszenie TEXT CHECK (podwyzszenie IN ('pogorszone','zle','intensywne','postep_techniczny')),  -- NULL = brak podwyższenia
  dzien_decyzji TEXT NOT NULL CHECK (date(dzien_decyzji) IS dzien_decyzji),
  powod TEXT NOT NULL CHECK (trim(powod) <> ''),
  cofa_id INTEGER UNIQUE REFERENCES srodek_trwaly_stawka (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Ulepszenie to wydatek podnoszący wartość. Część w tym ulepszeniu nie wchodzi do żadnej sumy.
CREATE TABLE srodek_trwaly_ulepszenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  data TEXT NOT NULL CHECK (date(data) IS data),   -- dzień oddania ulepszenia do używania
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  w_tym_czesci_gr INTEGER NOT NULL CHECK (w_tym_czesci_gr >= 0),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  cofa_id INTEGER UNIQUE REFERENCES srodek_trwaly_ulepszenie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK (w_tym_czesci_gr <= kwota_gr),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Odpis jest zapisem bez pozycji. Na KPiR trafia tylko wymiar podatkowy z kosztem, a reszta ma kpir_wpis_id NULL.
-- Zamknięcie okresu sprawdza usługa, bo ta sama tabela służy kilku księgom.
CREATE TABLE odpis_amortyzacyjny (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  wymiar TEXT NOT NULL CHECK (wymiar IN ('podatkowy','bilansowy')),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),   -- na ten dzień odpis liczy się do sumy
  kwota_gr INTEGER NOT NULL,
  w_tym_nkup_gr INTEGER NOT NULL,
  kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),   -- NULL = brak wpisu: inna księga, wymiar bilansowy albo koszt 0
  dekret_id INTEGER REFERENCES dekret (id),         -- NULL = wypełnia go tylko przeniesienie
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES odpis_amortyzacyjny (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_odpis_amortyzacyjny_storno ON odpis_amortyzacyjny (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE INDEX ix_odpis ON odpis_amortyzacyjny (srodek_trwaly_id, wymiar, od);

-- Składnik używany ponad rok: jedna czynna decyzja na środek. Różnica to kwota, której dotyczy odsetek.
CREATE TABLE srodek_po_roku (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_trwaly_id INTEGER NOT NULL REFERENCES srodek_trwaly (id),
  roznica_gr INTEGER NOT NULL,
  termin_odsetek TEXT NOT NULL CHECK (date(termin_odsetek) IS termin_odsetek),
  cofa_id INTEGER UNIQUE REFERENCES srodek_po_roku (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Odsetki od składnika po roku; wspolnik_id NULL oznacza właściciela JDG.
CREATE TABLE srodek_po_roku_odsetki (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_po_roku_id INTEGER NOT NULL REFERENCES srodek_po_roku (id),
  wspolnik_id INTEGER REFERENCES wspolnik (id),
  odsetki_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL
) STRICT;

-- Część różnicy przypadająca na miesiąc. Poprawka to storno i nowy wiersz.
CREATE TABLE srodek_po_roku_czesc (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  srodek_po_roku_id INTEGER NOT NULL REFERENCES srodek_po_roku (id),
  miesiac TEXT NOT NULL CHECK (date(miesiac || '-01') IS miesiac || '-01'),
  kwota_gr INTEGER NOT NULL,
  kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES srodek_po_roku_czesc (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_srodek_po_roku_czesc_storno ON srodek_po_roku_czesc (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Różnica kursowa jednej zapłaty. kwota_gr jest ze znakiem, a 0 jest dozwolone.
-- Najwyżej jedna faktura. srodek_trwaly_id jest wypełniony, gdy różnica zmienia wartość przyjętego środka.
CREATE TABLE roznica_kursowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('przychod','koszt','srodki_wlasne')),
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id),
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  zaplata_id INTEGER REFERENCES zaplata (id),      -- NULL = różnica bez wiersza zapłaty
  data_zaplaty TEXT NOT NULL CHECK (date(data_zaplaty) IS data_zaplaty),
  waluta TEXT NOT NULL,
  kwota_wal TEXT NOT NULL,
  kurs_poczatkowy TEXT NOT NULL,
  data_kursu_poczatkowego TEXT NOT NULL CHECK (date(data_kursu_poczatkowego) IS data_kursu_poczatkowego),
  tabela_poczatkowa TEXT,                          -- NULL = kurs faktyczny
  kurs_zaplaty TEXT NOT NULL,
  data_kursu_zaplaty TEXT NOT NULL CHECK (date(data_kursu_zaplaty) IS data_kursu_zaplaty),
  tabela_zaplaty TEXT,                             -- NULL = kurs faktyczny
  kwota_gr INTEGER NOT NULL,
  do_wartosci_srodka INTEGER NOT NULL CHECK (do_wartosci_srodka IN (0,1)),
  srodek_trwaly_id INTEGER REFERENCES srodek_trwaly (id),
  kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),  -- NULL przy zerze i przy środku trwałym
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES roznica_kursowa (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK (faktura_sprzedazy_id IS NULL OR faktura_zakupu_id IS NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_roznica_kursowa_storno ON roznica_kursowa (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Wyzwalacze srodek_trwaly.
CREATE TRIGGER trg_srodek_trwaly_usun BEFORE DELETE ON srodek_trwaly
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;

-- Wyzwalacze srodek_trwaly_stawka.
CREATE TRIGGER trg_srodek_trwaly_stawka_zmiana BEFORE UPDATE ON srodek_trwaly_stawka
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.od IS NOT OLD.od OR NEW.stawka IS NOT OLD.stawka OR NEW.wspolczynnik IS NOT OLD.wspolczynnik OR NEW.podwyzszenie IS NOT OLD.podwyzszenie OR NEW.dzien_decyzji IS NOT OLD.dzien_decyzji OR NEW.powod IS NOT OLD.powod OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_stawka_usun BEFORE DELETE ON srodek_trwaly_stawka
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_trwaly_stawka_podmiana_wstaw BEFORE INSERT ON srodek_trwaly_stawka
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_stawka p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_stawka_podmiana_zmiana BEFORE UPDATE ON srodek_trwaly_stawka
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_stawka p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_stawka_cofa BEFORE INSERT ON srodek_trwaly_stawka
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_trwaly_stawka o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_srodek_trwaly_stawka_czynny BEFORE INSERT ON srodek_trwaly_stawka
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM srodek_trwaly_stawka s WHERE s.srodek_trwaly_id IS NEW.srodek_trwaly_id AND s.od IS NEW.od AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM srodek_trwaly_stawka c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Wyzwalacze srodek_trwaly_ulepszenie.
CREATE TRIGGER trg_srodek_trwaly_ulepszenie_zmiana BEFORE UPDATE ON srodek_trwaly_ulepszenie
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.w_tym_czesci_gr IS NOT OLD.w_tym_czesci_gr OR NEW.opis IS NOT OLD.opis OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_ulepszenie_usun BEFORE DELETE ON srodek_trwaly_ulepszenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_trwaly_ulepszenie_podmiana_wstaw BEFORE INSERT ON srodek_trwaly_ulepszenie
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_ulepszenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_ulepszenie_podmiana_zmiana BEFORE UPDATE ON srodek_trwaly_ulepszenie
WHEN EXISTS (SELECT 1 FROM srodek_trwaly_ulepszenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_trwaly_ulepszenie_cofa BEFORE INSERT ON srodek_trwaly_ulepszenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_trwaly_ulepszenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Wyzwalacze odpis_amortyzacyjny.
CREATE TRIGGER trg_odpis_amortyzacyjny_dopinane_kpir_wpis_id BEFORE UPDATE OF kpir_wpis_id ON odpis_amortyzacyjny
WHEN OLD.kpir_wpis_id IS NOT NULL AND NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_odpis_amortyzacyjny_zmiana BEFORE UPDATE ON odpis_amortyzacyjny
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.wymiar IS NOT OLD.wymiar OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.w_tym_nkup_gr IS NOT OLD.w_tym_nkup_gr OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_odpis_amortyzacyjny_usun BEFORE DELETE ON odpis_amortyzacyjny
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_odpis_amortyzacyjny_storno BEFORE INSERT ON odpis_amortyzacyjny
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM odpis_amortyzacyjny o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_odpis_amortyzacyjny_podmiana_wstaw BEFORE INSERT ON odpis_amortyzacyjny
WHEN EXISTS (SELECT 1 FROM odpis_amortyzacyjny p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_odpis_amortyzacyjny_podmiana_zmiana BEFORE UPDATE ON odpis_amortyzacyjny
WHEN EXISTS (SELECT 1 FROM odpis_amortyzacyjny p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Wyzwalacze srodek_po_roku.
CREATE TRIGGER trg_srodek_po_roku_zmiana BEFORE UPDATE ON srodek_po_roku
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.roznica_gr IS NOT OLD.roznica_gr OR NEW.termin_odsetek IS NOT OLD.termin_odsetek OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_usun BEFORE DELETE ON srodek_po_roku
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_po_roku_podmiana_wstaw BEFORE INSERT ON srodek_po_roku
WHEN EXISTS (SELECT 1 FROM srodek_po_roku p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_podmiana_zmiana BEFORE UPDATE ON srodek_po_roku
WHEN EXISTS (SELECT 1 FROM srodek_po_roku p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_cofa BEFORE INSERT ON srodek_po_roku
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM srodek_po_roku o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_srodek_po_roku_czynny BEFORE INSERT ON srodek_po_roku
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM srodek_po_roku s WHERE s.srodek_trwaly_id IS NEW.srodek_trwaly_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM srodek_po_roku c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Wyzwalacze srodek_po_roku_odsetki.
CREATE TRIGGER trg_srodek_po_roku_odsetki_zmiana BEFORE UPDATE ON srodek_po_roku_odsetki
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_po_roku_id IS NOT OLD.srodek_po_roku_id OR NEW.wspolnik_id IS NOT OLD.wspolnik_id OR NEW.odsetki_gr IS NOT OLD.odsetki_gr OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_odsetki_usun BEFORE DELETE ON srodek_po_roku_odsetki
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_po_roku_odsetki_podmiana_wstaw BEFORE INSERT ON srodek_po_roku_odsetki
WHEN EXISTS (SELECT 1 FROM srodek_po_roku_odsetki p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_odsetki_podmiana_zmiana BEFORE UPDATE ON srodek_po_roku_odsetki
WHEN EXISTS (SELECT 1 FROM srodek_po_roku_odsetki p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Wyzwalacze srodek_po_roku_czesc.
CREATE TRIGGER trg_srodek_po_roku_czesc_dopinane_kpir_wpis_id BEFORE UPDATE OF kpir_wpis_id ON srodek_po_roku_czesc
WHEN OLD.kpir_wpis_id IS NOT NULL AND NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_srodek_po_roku_czesc_zmiana BEFORE UPDATE ON srodek_po_roku_czesc
WHEN NEW.id IS NOT OLD.id OR NEW.srodek_po_roku_id IS NOT OLD.srodek_po_roku_id OR NEW.miesiac IS NOT OLD.miesiac OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_czesc_usun BEFORE DELETE ON srodek_po_roku_czesc
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_srodek_po_roku_czesc_storno BEFORE INSERT ON srodek_po_roku_czesc
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM srodek_po_roku_czesc o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_srodek_po_roku_czesc_podmiana_wstaw BEFORE INSERT ON srodek_po_roku_czesc
WHEN EXISTS (SELECT 1 FROM srodek_po_roku_czesc p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_srodek_po_roku_czesc_podmiana_zmiana BEFORE UPDATE ON srodek_po_roku_czesc
WHEN EXISTS (SELECT 1 FROM srodek_po_roku_czesc p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;

-- Wyzwalacze roznica_kursowa.
CREATE TRIGGER trg_roznica_kursowa_dopinane_kpir_wpis_id BEFORE UPDATE OF kpir_wpis_id ON roznica_kursowa
WHEN OLD.kpir_wpis_id IS NOT NULL AND NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_roznica_kursowa_zmiana BEFORE UPDATE ON roznica_kursowa
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.zaplata_id IS NOT OLD.zaplata_id OR NEW.data_zaplaty IS NOT OLD.data_zaplaty OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.kurs_poczatkowy IS NOT OLD.kurs_poczatkowy OR NEW.data_kursu_poczatkowego IS NOT OLD.data_kursu_poczatkowego OR NEW.tabela_poczatkowa IS NOT OLD.tabela_poczatkowa OR NEW.kurs_zaplaty IS NOT OLD.kurs_zaplaty OR NEW.data_kursu_zaplaty IS NOT OLD.data_kursu_zaplaty OR NEW.tabela_zaplaty IS NOT OLD.tabela_zaplaty OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.do_wartosci_srodka IS NOT OLD.do_wartosci_srodka OR NEW.srodek_trwaly_id IS NOT OLD.srodek_trwaly_id OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_roznica_kursowa_usun BEFORE DELETE ON roznica_kursowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_roznica_kursowa_storno BEFORE INSERT ON roznica_kursowa
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM roznica_kursowa o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_roznica_kursowa_podmiana_wstaw BEFORE INSERT ON roznica_kursowa
WHEN EXISTS (SELECT 1 FROM roznica_kursowa p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_roznica_kursowa_podmiana_zmiana BEFORE UPDATE ON roznica_kursowa
WHEN EXISTS (SELECT 1 FROM roznica_kursowa p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_roznica_kursowa_zamkniety BEFORE INSERT ON roznica_kursowa
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir') AND z.cofa_id IS NULL
    AND NEW.data_zaplaty BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
