-- Darowizny CIT przekazane i otrzymane. Cofnięcie to osobny wiersz z `cofa_id`, a wpis zostaje.
-- Kierunek mówi, które pola są wypełnione: cel przy przekazanej, osoba prawna przy otrzymanej.
CREATE TABLE cit_darowizna (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kierunek TEXT NOT NULL CHECK (kierunek IN ('przekazana','otrzymana')),
  data TEXT NOT NULL CHECK (date(data) IS data),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  cel TEXT CHECK (cel IN ('pozytek_publiczny','kult_religijny','ksztalcenie_zawodowe')),
  kontrahent TEXT NOT NULL CHECK (trim(kontrahent) <> ''),
  identyfikator TEXT,
  adres TEXT NOT NULL,
  udokumentowana INTEGER CHECK (udokumentowana IS NULL OR udokumentowana IN (0,1)),
  obdarowany_wykluczony INTEGER CHECK (obdarowany_wykluczony IS NULL OR obdarowany_wykluczony IN (0,1)),
  zaliczona_do_kosztow INTEGER CHECK (zaliczona_do_kosztow IS NULL OR zaliczona_do_kosztow IN (0,1)),
  rodzaj_darowizny TEXT CHECK (rodzaj_darowizny IS NULL OR rodzaj_darowizny IN ('gotowka','rzecz')),
  rzecz_kompletna_do_12_lat INTEGER CHECK (rzecz_kompletna_do_12_lat IS NULL OR rzecz_kompletna_do_12_lat IN (0,1)),
  osoba_prawna INTEGER CHECK (osoba_prawna IS NULL OR osoba_prawna IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES cit_darowizna (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK (rodzaj_darowizny IS NULL OR cel IS 'ksztalcenie_zawodowe'),
  CHECK ((kierunek = 'przekazana') = (cel IS NOT NULL)),
  CHECK ((kierunek = 'otrzymana') = (osoba_prawna IS NOT NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_darowizna_zmiana BEFORE UPDATE ON cit_darowizna
WHEN NEW.id IS NOT OLD.id OR NEW.kierunek IS NOT OLD.kierunek OR NEW.data IS NOT OLD.data OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.cel IS NOT OLD.cel OR NEW.kontrahent IS NOT OLD.kontrahent OR NEW.identyfikator IS NOT OLD.identyfikator OR NEW.adres IS NOT OLD.adres OR NEW.udokumentowana IS NOT OLD.udokumentowana OR NEW.obdarowany_wykluczony IS NOT OLD.obdarowany_wykluczony OR NEW.zaliczona_do_kosztow IS NOT OLD.zaliczona_do_kosztow OR NEW.rodzaj_darowizny IS NOT OLD.rodzaj_darowizny OR NEW.rzecz_kompletna_do_12_lat IS NOT OLD.rzecz_kompletna_do_12_lat OR NEW.osoba_prawna IS NOT OLD.osoba_prawna OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_darowizna_usun BEFORE DELETE ON cit_darowizna
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_darowizna_podmiana_wstaw BEFORE INSERT ON cit_darowizna
WHEN EXISTS (SELECT 1 FROM cit_darowizna p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_darowizna_podmiana_zmiana BEFORE UPDATE ON cit_darowizna
WHEN EXISTS (SELECT 1 FROM cit_darowizna p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_darowizna_cofa BEFORE INSERT ON cit_darowizna
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_darowizna o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
