-- Zgłoszenia ulg firmy. Treść zgłoszenia to JSON z kodeka; cofnięcie to osobny wiersz z `cofa_id`, a wiersz cofany zostaje.
CREATE TABLE ulga_zgloszenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ulga','doliczenie')),
  ulga TEXT NOT NULL CHECK (ulga IN ('prototyp','zwiekszenie_przychodow','termomodernizacja','sport_kultura_nauka',
    'zabytki','asi','terminal','wot','robotyzacja')),
  rok INTEGER NOT NULL,
  osoba_id INTEGER REFERENCES osoba (id),   -- NULL = właściciel JDG
  tresc TEXT NOT NULL,                      -- silnik.kodek.do_json zgłoszenia
  cofa_id INTEGER UNIQUE REFERENCES ulga_zgloszenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (rodzaj = 'ulga' OR ulga IN ('zwiekszenie_przychodow','termomodernizacja','zabytki','asi','robotyzacja')),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- wyzwalacze ulga_zgloszenie
CREATE TRIGGER trg_ulga_zgloszenie_zmiana BEFORE UPDATE ON ulga_zgloszenie
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.ulga IS NOT OLD.ulga OR NEW.rok IS NOT OLD.rok OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.tresc IS NOT OLD.tresc OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_zgloszenie_usun BEFORE DELETE ON ulga_zgloszenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ulga_zgloszenie_podmiana_wstaw BEFORE INSERT ON ulga_zgloszenie
WHEN EXISTS (SELECT 1 FROM ulga_zgloszenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_zgloszenie_podmiana_zmiana BEFORE UPDATE ON ulga_zgloszenie
WHEN EXISTS (SELECT 1 FROM ulga_zgloszenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ulga_zgloszenie_cofa BEFORE INSERT ON ulga_zgloszenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM ulga_zgloszenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_ulga_zgloszenie_czynny BEFORE INSERT ON ulga_zgloszenie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM ulga_zgloszenie s WHERE s.rodzaj IS NEW.rodzaj AND s.ulga IS NEW.ulga AND s.rok IS NEW.rok AND s.osoba_id IS NEW.osoba_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM ulga_zgloszenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
