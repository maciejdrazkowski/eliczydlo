-- Składnik majątku przy podatku od niezrealizowanych zysków, art. 24f i 24g ustawy o CIT. Cofnięcie to osobny wiersz z `cofa_id`,
-- a wiersz cofany zostaje. Jeden czynny składnik na dzień i nazwę, bez UNIQUE, bo cofnięty wiersz zostaje w tabeli.
CREATE TABLE cit_exit_skladnik (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  wartosc_rynkowa_gr INTEGER NOT NULL CHECK (wartosc_rynkowa_gr >= 0),
  wartosc_podatkowa_gr INTEGER NOT NULL CHECK (wartosc_podatkowa_gr >= 0),
  zostaje_w_polskim_zakladzie INTEGER NOT NULL CHECK (zostaje_w_polskim_zakladzie IN (0,1)),
  cel_czasowy TEXT NOT NULL CHECK (cel_czasowy IN ('brak','plynnosc','przewlaszczenie','wymogi_kapitalowe')),
  miesiace_przeniesienia INTEGER CHECK (miesiace_przeniesienia > 0),
  zwolniony_art_24h INTEGER NOT NULL CHECK (zwolniony_art_24h IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES cit_exit_skladnik (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)),
  CHECK (cel_czasowy = 'brak' OR miesiace_przeniesienia IS NOT NULL)) STRICT;

CREATE TRIGGER trg_cit_exit_skladnik_zmiana BEFORE UPDATE ON cit_exit_skladnik
WHEN NEW.id IS NOT OLD.id OR NEW.dzien IS NOT OLD.dzien OR NEW.nazwa IS NOT OLD.nazwa OR NEW.wartosc_rynkowa_gr IS NOT OLD.wartosc_rynkowa_gr OR NEW.wartosc_podatkowa_gr IS NOT OLD.wartosc_podatkowa_gr OR NEW.zostaje_w_polskim_zakladzie IS NOT OLD.zostaje_w_polskim_zakladzie OR NEW.cel_czasowy IS NOT OLD.cel_czasowy OR NEW.miesiace_przeniesienia IS NOT OLD.miesiace_przeniesienia OR NEW.zwolniony_art_24h IS NOT OLD.zwolniony_art_24h OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_exit_skladnik_usun BEFORE DELETE ON cit_exit_skladnik
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_exit_skladnik_podmiana_wstaw BEFORE INSERT ON cit_exit_skladnik
WHEN EXISTS (SELECT 1 FROM cit_exit_skladnik p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_exit_skladnik_podmiana_zmiana BEFORE UPDATE ON cit_exit_skladnik
WHEN EXISTS (SELECT 1 FROM cit_exit_skladnik p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_exit_skladnik_cofa BEFORE INSERT ON cit_exit_skladnik
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_exit_skladnik o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_cit_exit_skladnik_czynny BEFORE INSERT ON cit_exit_skladnik
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_exit_skladnik s WHERE s.dzien IS NEW.dzien AND s.nazwa IS NEW.nazwa AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_exit_skladnik c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
