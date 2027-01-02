-- Wpis KPiR: nagłówek z kolumnami księgi, kwoty na kolumny i wzorzec 1 z FD.
-- Storno odwraca wpis do zera, poprawka idzie przez `koryguje_id`. Zatwierdzony wpis się nie zmienia.
CREATE TABLE kpir_wpis (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  lp INTEGER,                          -- NULL tylko w roboczym
  data_ujecia TEXT NOT NULL CHECK (date(data_ujecia) IS data_ujecia),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES kpir_wpis (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,                   -- NULL = roboczy
  utworzono TEXT NOT NULL,
  numer_ksef TEXT,                     -- NULL = brak numeru KSeF
  numer_dowodu TEXT,                   -- NULL = brak numeru dowodu
  kontrahent_identyfikator TEXT,       -- NULL = brak danych kontrahenta
  kontrahent_nazwa TEXT,
  kontrahent_adres TEXT,
  w_tym_natura_gr INTEGER,             -- NULL = wpis nie dotyczy wynagrodzeń w naturze
  opis_br TEXT,
  uwagi TEXT,
  oznaczenie TEXT CHECK (oznaczenie IN ('zwykly','zbycie_skladnika','skladki_spoleczne_wlasciciela','skladka_zdrowotna_wlasciciela')),
                                       -- NULL = wpis przeniesiony, użytkownik jeszcze nie wskazał rodzaju
  kasowa INTEGER NOT NULL CHECK (kasowa IN (0,1)),
  rodzaj_dowodu TEXT NOT NULL CHECK (rodzaj_dowodu IN ('faktura','raport_fiskalny','dowod_wewnetrzny','opis_dostawy','zmniejszenie_22p','inny')),
  zrodlo TEXT NOT NULL,                -- wartości ZrodloWpisu; sprawdza je usługa
  zrodlo_id INTEGER,                   -- NULL tylko przy 'reczny'
  czesc INTEGER NOT NULL CHECK (czesc >= 1),   -- 1, a przy koszcie dzielonym na lata kolejny numer
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),       -- NULL = wpis nie dotyczy faktury zakupu
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id), -- NULL = wpis nie dotyczy faktury sprzedaży
  CHECK ((zrodlo = 'reczny') = (zrodlo_id IS NULL)),
  CHECK (faktura_zakupu_id IS NULL OR faktura_sprzedazy_id IS NULL),
  CHECK (kontrahent_identyfikator IS NULL OR (kontrahent_nazwa IS NULL AND kontrahent_adres IS NULL)),
  UNIQUE (rok, lp),
  CHECK (zatwierdzono IS NULL OR lp IS NOT NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_kpir_wpis_storno ON kpir_wpis (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Kwota wpisu w jednej kolumnie KPiR. Kolumnę liczbową daje FC na dzień, tu zapisuje się jej kod.
CREATE TABLE kpir_wpis_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wpis_id INTEGER NOT NULL REFERENCES kpir_wpis (id),
  kolumna TEXT NOT NULL,               -- kod znaczenia; numer kolumny daje FC na dzień
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (wpis_id, kolumna)
) STRICT;

-- Wpłata do urzędu dostaje wpis KPiR, ale nigdy nie ma naraz wpisu KPiR i dekretu.
ALTER TABLE wplata ADD COLUMN kpir_wpis_id INTEGER REFERENCES kpir_wpis (id) CHECK (kpir_wpis_id IS NULL OR dekret_id IS NULL);

-- Wyzwalacze wplata: zdjęcie wzorcowych i wklejenie wyniku wyzwalacze() z nową kolumną.
DROP TRIGGER trg_wplata_czynny;
DROP TRIGGER trg_wplata_dopinane_dekret_id;
DROP TRIGGER trg_wplata_dopinane_dokument_id;
DROP TRIGGER trg_wplata_dopinane_pewnosc;
DROP TRIGGER trg_wplata_dopinane_wyciag_pozycja_id;
DROP TRIGGER trg_wplata_podmiana_wstaw;
DROP TRIGGER trg_wplata_podmiana_zmiana;
DROP TRIGGER trg_wplata_storno;
DROP TRIGGER trg_wplata_usun;
DROP TRIGGER trg_wplata_zmiana;
-- WYZWALACZE-START

CREATE TRIGGER trg_kpir_wpis_dopinane_numer_ksef BEFORE UPDATE OF numer_ksef ON kpir_wpis
WHEN OLD.numer_ksef IS NOT NULL AND NEW.numer_ksef IS NOT OLD.numer_ksef
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_dopinane_numer_dowodu BEFORE UPDATE OF numer_dowodu ON kpir_wpis
WHEN OLD.numer_dowodu IS NOT NULL AND NEW.numer_dowodu IS NOT OLD.numer_dowodu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_dopinane_oznaczenie BEFORE UPDATE OF oznaczenie ON kpir_wpis
WHEN OLD.oznaczenie IS NOT NULL AND NEW.oznaczenie IS NOT OLD.oznaczenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_dopinane_faktura_zakupu_id BEFORE UPDATE OF faktura_zakupu_id ON kpir_wpis
WHEN OLD.faktura_zakupu_id IS NOT NULL AND NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_zmiana BEFORE UPDATE ON kpir_wpis
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.rok IS NOT OLD.rok OR NEW.lp IS NOT OLD.lp OR NEW.data_ujecia IS NOT OLD.data_ujecia OR NEW.opis IS NOT OLD.opis OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.kontrahent_identyfikator IS NOT OLD.kontrahent_identyfikator OR NEW.kontrahent_nazwa IS NOT OLD.kontrahent_nazwa OR NEW.kontrahent_adres IS NOT OLD.kontrahent_adres OR NEW.w_tym_natura_gr IS NOT OLD.w_tym_natura_gr OR NEW.opis_br IS NOT OLD.opis_br OR NEW.uwagi IS NOT OLD.uwagi OR NEW.kasowa IS NOT OLD.kasowa OR NEW.rodzaj_dowodu IS NOT OLD.rodzaj_dowodu OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.zrodlo_id IS NOT OLD.zrodlo_id OR NEW.czesc IS NOT OLD.czesc OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego zapisu nie zmienia się. Popraw go storno.'); END;
CREATE TRIGGER trg_kpir_wpis_usun BEFORE DELETE ON kpir_wpis
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_kpir_wpis_wstaw BEFORE INSERT ON kpir_wpis
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_kpir_wpis_kwota_wstaw BEFORE INSERT ON kpir_wpis_kwota
WHEN EXISTS (SELECT 1 FROM kpir_wpis h WHERE h.id = NEW.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_kwota_zmiana BEFORE UPDATE ON kpir_wpis_kwota
WHEN EXISTS (SELECT 1 FROM kpir_wpis h WHERE h.id = OLD.wpis_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM kpir_wpis h WHERE h.id = NEW.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_kwota_usun BEFORE DELETE ON kpir_wpis_kwota
WHEN EXISTS (SELECT 1 FROM kpir_wpis h WHERE h.id = OLD.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_kpir_wpis_storno BEFORE UPDATE OF zatwierdzono ON kpir_wpis
WHEN NEW.zatwierdzono IS NOT NULL AND NEW.rodzaj_zapisu = 'storno' AND (
  NOT EXISTS (SELECT 1 FROM kpir_wpis o WHERE o.id = NEW.koryguje_id AND o.zatwierdzono IS NOT NULL AND o.rodzaj_zapisu <> 'storno')
  OR EXISTS (SELECT 1 FROM kpir_wpis_kwota WHERE wpis_id IN (NEW.id, NEW.koryguje_id) GROUP BY kolumna HAVING SUM(kwota_gr) <> 0))
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zatwierdzonego zapisu do zera.'); END;
CREATE TRIGGER trg_kpir_wpis_pusty BEFORE UPDATE OF zatwierdzono ON kpir_wpis
WHEN NEW.zatwierdzono IS NOT NULL AND NOT EXISTS (SELECT 1 FROM kpir_wpis_kwota x WHERE x.wpis_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_pusty|Zapisu bez pozycji nie zatwierdza się.'); END;
CREATE TRIGGER trg_kpir_wpis_podmiana_wstaw BEFORE INSERT ON kpir_wpis
WHEN EXISTS (SELECT 1 FROM kpir_wpis p WHERE (p.id = NEW.id OR (p.rok = NEW.rok AND p.lp = NEW.lp) OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kpir_wpis_podmiana_zmiana BEFORE UPDATE ON kpir_wpis
WHEN EXISTS (SELECT 1 FROM kpir_wpis p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.rok = NEW.rok AND p.lp = NEW.lp) OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_kpir_wpis_zamkniety BEFORE UPDATE OF zatwierdzono ON kpir_wpis
WHEN NEW.zatwierdzono IS NOT NULL AND EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('kpir') AND z.cofa_id IS NULL
    AND NEW.data_ujecia BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_kpir_wpis_czynny BEFORE INSERT ON kpir_wpis
WHEN NEW.rodzaj_zapisu <> 'storno' AND NEW.zrodlo_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM kpir_wpis s WHERE s.zrodlo IS NEW.zrodlo AND s.zrodlo_id IS NEW.zrodlo_id AND s.faktura_zakupu_id IS NEW.faktura_zakupu_id AND s.czesc IS NEW.czesc AND s.zrodlo_id IS NOT NULL AND s.rodzaj_zapisu <> 'storno'
    AND NOT EXISTS (SELECT 1 FROM kpir_wpis c WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno'))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

CREATE TRIGGER trg_wplata_dopinane_wyciag_pozycja_id BEFORE UPDATE OF wyciag_pozycja_id ON wplata
WHEN OLD.wyciag_pozycja_id IS NOT NULL AND NEW.wyciag_pozycja_id IS NOT OLD.wyciag_pozycja_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_pewnosc BEFORE UPDATE OF pewnosc ON wplata
WHEN OLD.pewnosc IS NOT NULL AND NEW.pewnosc IS NOT OLD.pewnosc
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_dokument_id BEFORE UPDATE OF dokument_id ON wplata
WHEN OLD.dokument_id IS NOT NULL AND NEW.dokument_id IS NOT OLD.dokument_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_dekret_id BEFORE UPDATE OF dekret_id ON wplata
WHEN OLD.dekret_id IS NOT NULL AND NEW.dekret_id IS NOT OLD.dekret_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_kpir_wpis_id BEFORE UPDATE OF kpir_wpis_id ON wplata
WHEN OLD.kpir_wpis_id IS NOT NULL AND NEW.kpir_wpis_id IS NOT OLD.kpir_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_zmiana BEFORE UPDATE ON wplata
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.okres IS NOT OLD.okres OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.uwagi IS NOT OLD.uwagi OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.okres_obrotowy_id IS NOT OLD.okres_obrotowy_id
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
