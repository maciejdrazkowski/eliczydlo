-- Ewidencja przychodów ryczałtu: jeden wiersz na pozycję dowodu, zapis idzie w jednej transakcji.
-- Wyzwalacze są z generatora wzorców. Indeks storna jest jak w `vat_wpis`: jedno storno na zapis.

CREATE TABLE ryczalt_przychod (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_wpisu TEXT NOT NULL CHECK (date(data_wpisu) IS data_wpisu),
  data_uzyskania TEXT NOT NULL CHECK (date(data_uzyskania) IS data_uzyskania),
  numer_dowodu TEXT NOT NULL CHECK (length(trim(numer_dowodu)) BETWEEN 1 AND 256),
  rodzaj_wpisu TEXT NOT NULL CHECK (rodzaj_wpisu IN ('przychod','zmniejszenie','roznica_kursowa','zbycie')),
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('dzialalnosc','najem_prywatny')),
  punkt TEXT NOT NULL CHECK (punkt IN ('1','1b','2','2a','2b','3','4','5','6','7','zbycie_praw')),
  kwota_gr INTEGER NOT NULL,
  podmiot_powiazany INTEGER CHECK (podmiot_powiazany IN (0,1)),  -- NULL = brak odpowiedzi albo nie dotyczy
  dotyczy_id INTEGER REFERENCES ryczalt_przychod (id),           -- wpis, który obniża zmniejszenie; NULL = inny rodzaj
  punkt_reszty TEXT CHECK (punkt_reszty IN ('1','1b','2','2a','2b','3','4','5','6','7','zbycie_praw')),  -- NULL = nie wskazano
  stawka_przeniesiona TEXT,                                      -- stawka ze starego programu; NULL = wpis nowy
  nr_ksef TEXT, kontrahent_kraj TEXT, kontrahent_numer TEXT,     -- NULL = nie ma albo nie podano
  bez_kontrahenta INTEGER CHECK (bez_kontrahenta IN (0,1)),      -- NULL = nie ustalono
  data_otrzymania TEXT CHECK (date(data_otrzymania) IS data_otrzymania),  -- NULL = nie podano
  uwagi TEXT,                                                    -- NULL = brak
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES ryczalt_przychod (id), powod_korekty TEXT, utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL)),
  CHECK (rodzaj_wpisu = 'zmniejszenie' OR dotyczy_id IS NULL)
) STRICT;
CREATE UNIQUE INDEX uq_ryczalt_przychod_storno ON ryczalt_przychod (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE INDEX ix_ryczalt_przychod_data_uzyskania ON ryczalt_przychod (data_uzyskania);

CREATE TRIGGER trg_ryczalt_przychod_dopinane_nr_ksef BEFORE UPDATE OF nr_ksef ON ryczalt_przychod
WHEN OLD.nr_ksef IS NOT NULL AND NEW.nr_ksef IS NOT OLD.nr_ksef
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_dopinane_kontrahent_kraj BEFORE UPDATE OF kontrahent_kraj ON ryczalt_przychod
WHEN OLD.kontrahent_kraj IS NOT NULL AND NEW.kontrahent_kraj IS NOT OLD.kontrahent_kraj
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_dopinane_kontrahent_numer BEFORE UPDATE OF kontrahent_numer ON ryczalt_przychod
WHEN OLD.kontrahent_numer IS NOT NULL AND NEW.kontrahent_numer IS NOT OLD.kontrahent_numer
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_dopinane_bez_kontrahenta BEFORE UPDATE OF bez_kontrahenta ON ryczalt_przychod
WHEN OLD.bez_kontrahenta IS NOT NULL AND NEW.bez_kontrahenta IS NOT OLD.bez_kontrahenta
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_zmiana BEFORE UPDATE ON ryczalt_przychod
WHEN NEW.id IS NOT OLD.id OR NEW.data_wpisu IS NOT OLD.data_wpisu OR NEW.data_uzyskania IS NOT OLD.data_uzyskania OR NEW.numer_dowodu IS NOT OLD.numer_dowodu OR NEW.rodzaj_wpisu IS NOT OLD.rodzaj_wpisu OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.punkt IS NOT OLD.punkt OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.podmiot_powiazany IS NOT OLD.podmiot_powiazany OR NEW.dotyczy_id IS NOT OLD.dotyczy_id OR NEW.punkt_reszty IS NOT OLD.punkt_reszty OR NEW.stawka_przeniesiona IS NOT OLD.stawka_przeniesiona OR NEW.data_otrzymania IS NOT OLD.data_otrzymania OR NEW.uwagi IS NOT OLD.uwagi OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ryczalt_przychod_usun BEFORE DELETE ON ryczalt_przychod
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_storno BEFORE INSERT ON ryczalt_przychod
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM ryczalt_przychod o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_ryczalt_przychod_podmiana_wstaw BEFORE INSERT ON ryczalt_przychod
WHEN EXISTS (SELECT 1 FROM ryczalt_przychod p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ryczalt_przychod_podmiana_zmiana BEFORE UPDATE ON ryczalt_przychod
WHEN EXISTS (SELECT 1 FROM ryczalt_przychod p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ryczalt_przychod_zamkniety BEFORE INSERT ON ryczalt_przychod
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('ryczalt') AND z.cofa_id IS NULL
    AND NEW.data_uzyskania BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
