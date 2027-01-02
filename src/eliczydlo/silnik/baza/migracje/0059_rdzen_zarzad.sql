-- Członkowie zarządu spółki z o.o.: kartoteka z datami mandatu. Wycofany wiersz zostaje, a skład zarządu jest tylko tutaj.
CREATE TABLE czlonek_zarzadu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  imie TEXT NOT NULL,
  nazwisko TEXT NOT NULL,
  funkcja TEXT NOT NULL,
  osoba_id INTEGER REFERENCES osoba (id),
  powolano TEXT NOT NULL CHECK (date(powolano) IS powolano),
  kadencja_lat INTEGER CHECK (kadencja_lat IS NULL OR kadencja_lat > 1),
  umowa_do TEXT CHECK (umowa_do IS NULL OR date(umowa_do) IS umowa_do),
  ostatni_rok_do TEXT CHECK (ostatni_rok_do IS NULL OR date(ostatni_rok_do) IS ostatni_rok_do),
  wspolna_od TEXT CHECK (wspolna_od IS NULL OR date(wspolna_od) IS wspolna_od),
  koniec TEXT CHECK (koniec IS NULL OR date(koniec) IS koniec),
  powod_konca TEXT CHECK (powod_konca IS NULL OR powod_konca IN ('rezygnacja', 'odwolanie', 'smierc')),
  wycofano TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((koniec IS NULL) = (powod_konca IS NULL))
) STRICT;

CREATE TRIGGER trg_czlonek_zarzadu_usun BEFORE DELETE ON czlonek_zarzadu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
