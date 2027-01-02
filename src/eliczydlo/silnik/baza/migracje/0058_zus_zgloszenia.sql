CREATE TABLE okres_wspolnika_zgloszenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres_wspolnika_id INTEGER NOT NULL REFERENCES okres_wspolnika (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ZUA','ZZA','ZWUA')),
  plik_id INTEGER REFERENCES plik (id),                    -- NULL = bez pliku w programie
  zlozono TEXT CHECK (zlozono IS NULL OR date(zlozono) IS zlozono),  -- NULL = przygotowane, nie złożone
  zlozenie_id INTEGER UNIQUE REFERENCES zlozenie (id),
  utworzono TEXT NOT NULL,
  CHECK ((zlozono IS NULL) = (zlozenie_id IS NULL)),
  CHECK (plik_id IS NOT NULL OR zlozono IS NOT NULL)) STRICT;
CREATE TRIGGER trg_okres_wspolnika_zgloszenie_dopinane_zlozono BEFORE UPDATE OF zlozono ON okres_wspolnika_zgloszenie
WHEN OLD.zlozono IS NOT NULL AND NEW.zlozono IS NOT OLD.zlozono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_okres_wspolnika_zgloszenie_dopinane_zlozenie_id BEFORE UPDATE OF zlozenie_id ON okres_wspolnika_zgloszenie
WHEN OLD.zlozenie_id IS NOT NULL AND NEW.zlozenie_id IS NOT OLD.zlozenie_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_okres_wspolnika_zgloszenie_zmiana BEFORE UPDATE ON okres_wspolnika_zgloszenie
WHEN NEW.id IS NOT OLD.id OR NEW.okres_wspolnika_id IS NOT OLD.okres_wspolnika_id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.plik_id IS NOT OLD.plik_id OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_zgloszenie_usun BEFORE DELETE ON okres_wspolnika_zgloszenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_okres_wspolnika_zgloszenie_podmiana_wstaw BEFORE INSERT ON okres_wspolnika_zgloszenie
WHEN EXISTS (SELECT 1 FROM okres_wspolnika_zgloszenie p WHERE (p.id = NEW.id OR (p.zlozenie_id = NEW.zlozenie_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_okres_wspolnika_zgloszenie_podmiana_zmiana BEFORE UPDATE ON okres_wspolnika_zgloszenie
WHEN EXISTS (SELECT 1 FROM okres_wspolnika_zgloszenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.zlozenie_id = NEW.zlozenie_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
