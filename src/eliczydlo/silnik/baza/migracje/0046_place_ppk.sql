-- Zdarzenia umowy o prowadzenie PPK: zawarcie, rezygnacja, wniosek i wysokość wpłat. Cofnięcie to osobny wiersz z `cofa_id`, a cofnięty wiersz zostaje.
CREATE TABLE ppk_zdarzenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('umowa_o_prowadzenie','rezygnacja','wniosek','wysokosc')),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),                -- dzień zawarcia albo złożenia
  podstawowa TEXT, dodatkowa_uczestnika TEXT, dodatkowa_pracodawcy TEXT,   -- ułamki; NULL = zdarzenie nie zmienia wysokości
  cofa_id INTEGER UNIQUE REFERENCES ppk_zdarzenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)),
  CHECK ((rodzaj = 'wysokosc') = (podstawowa IS NOT NULL)),
  CHECK ((podstawowa IS NULL) = (dodatkowa_uczestnika IS NULL)),
  CHECK ((podstawowa IS NULL) = (dodatkowa_pracodawcy IS NULL))) STRICT;

-- wyzwalacze ppk_zdarzenie
CREATE TRIGGER trg_ppk_zdarzenie_zmiana BEFORE UPDATE ON ppk_zdarzenie
WHEN NEW.id IS NOT OLD.id OR NEW.umowa_placowa_id IS NOT OLD.umowa_placowa_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.dzien IS NOT OLD.dzien OR NEW.podstawowa IS NOT OLD.podstawowa OR NEW.dodatkowa_uczestnika IS NOT OLD.dodatkowa_uczestnika OR NEW.dodatkowa_pracodawcy IS NOT OLD.dodatkowa_pracodawcy OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ppk_zdarzenie_usun BEFORE DELETE ON ppk_zdarzenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ppk_zdarzenie_podmiana_wstaw BEFORE INSERT ON ppk_zdarzenie
WHEN EXISTS (SELECT 1 FROM ppk_zdarzenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ppk_zdarzenie_podmiana_zmiana BEFORE UPDATE ON ppk_zdarzenie
WHEN EXISTS (SELECT 1 FROM ppk_zdarzenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ppk_zdarzenie_cofa BEFORE INSERT ON ppk_zdarzenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM ppk_zdarzenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_ppk_zdarzenie_czynny BEFORE INSERT ON ppk_zdarzenie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM ppk_zdarzenie s WHERE s.umowa_placowa_id IS NEW.umowa_placowa_id AND s.rodzaj IS NEW.rodzaj AND s.dzien IS NEW.dzien AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM ppk_zdarzenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
