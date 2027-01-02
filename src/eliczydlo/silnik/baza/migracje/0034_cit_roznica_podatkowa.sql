-- Różnice podatkowe CIT. Cofnięcie to osobny wiersz z `cofa_id`, a wpis zostaje. Charakter i odpowiedź o księgach
-- dopina się raz, z NULL na wartość. Jedna czynna różnica na miesiąc DRA i datę ujęcia, bez UNIQUE, bo cofnięty wiersz zostaje.
CREATE TABLE roznica_podatkowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('nkup','przychod_niepodatkowy','koszt_podatkowy_spoza_ksiag','przychod_podatkowy_spoza_ksiag')),
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('inne','kapitalowe')),
  kategoria TEXT CHECK (kategoria IN ('reprezentacja','darowizna','podatek_dochodowy','grzywna','oplata_sankcyjna','vat','inna',
    'samochod_odpis','samochod_ubezpieczenie','samochod_oplaty','samochod_uzywanie','odsetki_niezaplacone','kapital_wlasny',
    'dlug_na_nabycie_spolki','dlug_na_kapital','odpis_naleznosci','odpis_sfinansowany','platnosc_bez_rachunku',
    'roznica_kursowa','amortyzacja','wynagrodzenia_i_skladki')),
  charakter TEXT CHECK (charakter IN ('trwaly','przejsciowy')),
  rok_ujecia_w_ksiegach INTEGER CHECK (rok_ujecia_w_ksiegach BETWEEN 1990 AND 9999),
  nieujete_w_ksiegach INTEGER CHECK (nieujete_w_ksiegach = 1),
  data_ujecia TEXT NOT NULL CHECK (date(data_ujecia) IS data_ujecia),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  podstawa_prawna TEXT NOT NULL,
  dekret_id INTEGER,
  okres_dra TEXT,                                   -- RRRR-MM, NULL = różnica bez miesiąca DRA
  pozycja_placy_id INTEGER,                         -- bez klucza obcego: tabela pozycji należy do `place`
  ppk INTEGER NOT NULL DEFAULT 0 CHECK (ppk IN (0,1)),
  odwraca_id INTEGER REFERENCES roznica_podatkowa (id),
  dotyczy_id INTEGER REFERENCES roznica_podatkowa (id),
  cofa_id INTEGER UNIQUE REFERENCES roznica_podatkowa (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK (rodzaj <> 'nkup' OR kategoria IS NOT NULL OR cofa_id IS NOT NULL),
  CHECK (rok_ujecia_w_ksiegach IS NULL OR nieujete_w_ksiegach IS NULL),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_roznica_podatkowa_dopinane_charakter BEFORE UPDATE OF charakter ON roznica_podatkowa
WHEN OLD.charakter IS NOT NULL AND NEW.charakter IS NOT OLD.charakter
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_roznica_podatkowa_dopinane_rok_ujecia_w_ksiegach BEFORE UPDATE OF rok_ujecia_w_ksiegach ON roznica_podatkowa
WHEN OLD.rok_ujecia_w_ksiegach IS NOT NULL AND NEW.rok_ujecia_w_ksiegach IS NOT OLD.rok_ujecia_w_ksiegach
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_roznica_podatkowa_dopinane_nieujete_w_ksiegach BEFORE UPDATE OF nieujete_w_ksiegach ON roznica_podatkowa
WHEN OLD.nieujete_w_ksiegach IS NOT NULL AND NEW.nieujete_w_ksiegach IS NOT OLD.nieujete_w_ksiegach
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_roznica_podatkowa_zmiana BEFORE UPDATE ON roznica_podatkowa
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.kategoria IS NOT OLD.kategoria OR NEW.data_ujecia IS NOT OLD.data_ujecia OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.opis IS NOT OLD.opis OR NEW.podstawa_prawna IS NOT OLD.podstawa_prawna OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.okres_dra IS NOT OLD.okres_dra OR NEW.pozycja_placy_id IS NOT OLD.pozycja_placy_id OR NEW.ppk IS NOT OLD.ppk OR NEW.odwraca_id IS NOT OLD.odwraca_id OR NEW.dotyczy_id IS NOT OLD.dotyczy_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_roznica_podatkowa_usun BEFORE DELETE ON roznica_podatkowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_roznica_podatkowa_podmiana_wstaw BEFORE INSERT ON roznica_podatkowa
WHEN EXISTS (SELECT 1 FROM roznica_podatkowa p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_roznica_podatkowa_podmiana_zmiana BEFORE UPDATE ON roznica_podatkowa
WHEN EXISTS (SELECT 1 FROM roznica_podatkowa p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_roznica_podatkowa_cofa BEFORE INSERT ON roznica_podatkowa
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM roznica_podatkowa o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_roznica_podatkowa_czynny BEFORE INSERT ON roznica_podatkowa
WHEN NEW.cofa_id IS NULL AND NEW.okres_dra IS NOT NULL AND EXISTS (
    SELECT 1 FROM roznica_podatkowa s WHERE s.okres_dra IS NEW.okres_dra AND s.data_ujecia IS NEW.data_ujecia AND s.okres_dra IS NOT NULL AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM roznica_podatkowa c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
