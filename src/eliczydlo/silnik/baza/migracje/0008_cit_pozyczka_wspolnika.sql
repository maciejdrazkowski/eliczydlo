-- Pożyczki ze wspólnikiem. Kwota, data i kierunek nie zmieniają się po zapisie: poprawka to wycofanie i nowy wpis.
-- Jedyną zmianą w wierszu jest wycofanie, które wypełnia `wycofano` i `powod_wycofania`, więc wiersz zostaje w bazie.
CREATE TABLE pozyczka_wspolnika (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kierunek TEXT NOT NULL CHECK (kierunek IN ('od_wspolnika','dla_wspolnika')),
  wspolnik_nazwa TEXT NOT NULL CHECK (trim(wspolnik_nazwa) <> ''),
  data TEXT NOT NULL CHECK (date(data) IS data),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr > 0),
  oprocentowana INTEGER CHECK (oprocentowana IN (0,1)),  -- NULL = przeniesiona, nie wiadomo
  wycofano TEXT, powod_wycofania TEXT, utworzono TEXT NOT NULL,
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
CREATE TRIGGER trg_pozyczka_wspolnika_usun BEFORE DELETE ON pozyczka_wspolnika
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
