-- Ewidencja prezentów osób (art. 7 ust. 4 pkt 1 ustawy o VAT). Zapis bez pozycji: cofnięcie to storno,
-- a poprawka dopisuje nowy wiersz bez wpisu VAT, bo wiersz z wpisem VAT nie zmienia się po zapisie.
CREATE TABLE vat_prezent (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  osoba TEXT NOT NULL CHECK (trim(osoba) <> ''),
  data TEXT NOT NULL CHECK (date(data) IS data),
  opis TEXT NOT NULL,
  wartosc_gr INTEGER NOT NULL,
  stawka TEXT NOT NULL CHECK (stawka IN ('podstawowa','obnizona','obnizona_druga')),
  prawo_do_odliczenia INTEGER NOT NULL CHECK (prawo_do_odliczenia IN (0,1)),
  vat_wpis_id INTEGER REFERENCES vat_wpis (id),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES vat_prezent (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_vat_prezent_storno ON vat_prezent (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE TRIGGER trg_vat_prezent_dopinane_vat_wpis_id BEFORE UPDATE OF vat_wpis_id ON vat_prezent
WHEN OLD.vat_wpis_id IS NOT NULL AND NEW.vat_wpis_id IS NOT OLD.vat_wpis_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_vat_prezent_zmiana BEFORE UPDATE ON vat_prezent
WHEN NEW.id IS NOT OLD.id OR NEW.osoba IS NOT OLD.osoba OR NEW.data IS NOT OLD.data OR NEW.opis IS NOT OLD.opis OR NEW.wartosc_gr IS NOT OLD.wartosc_gr OR NEW.stawka IS NOT OLD.stawka OR NEW.prawo_do_odliczenia IS NOT OLD.prawo_do_odliczenia OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_prezent_usun BEFORE DELETE ON vat_prezent
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_prezent_storno BEFORE INSERT ON vat_prezent
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM vat_prezent o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.wartosc_gr IS -o.wartosc_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_vat_prezent_podmiana_wstaw BEFORE INSERT ON vat_prezent
WHEN EXISTS (SELECT 1 FROM vat_prezent p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_prezent_podmiana_zmiana BEFORE UPDATE ON vat_prezent
WHEN EXISTS (SELECT 1 FROM vat_prezent p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_prezent_zamkniety BEFORE INSERT ON vat_prezent
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('vat') AND z.cofa_id IS NULL
    AND NEW.data BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
