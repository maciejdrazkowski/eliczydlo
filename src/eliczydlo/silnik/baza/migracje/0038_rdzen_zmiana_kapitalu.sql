-- Zmiany kapitału zakładowego: stan początkowy, podwyższenie, obniżenie i umorzenie udziałów. Wycofany wpis zostaje.
CREATE TABLE zmiana_kapitalu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('podwyzszenie','obnizenie','umorzenie','stan_poczatkowy')),
  uchwala_id INTEGER REFERENCES uchwala_wspolnikow (id),   -- NULL przy stanie początkowym i umorzeniu z umowy
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),        -- dzień uchwały, zdarzenia albo stanu
  zmiana_gr INTEGER NOT NULL,                              -- ze znakiem; umorzenie z czystego zysku 0; stan to cały kapitał
  nominal_umorzony_gr INTEGER CHECK (nominal_umorzony_gr IS NULL OR nominal_umorzony_gr > 0),
  ogloszono TEXT CHECK (ogloszono IS NULL OR date(ogloszono) IS ogloszono),
  wpisano TEXT CHECK (wpisano IS NULL OR date(wpisano) IS wpisano),
  zdarzenie_id INTEGER REFERENCES zdarzenie_podmiotu (id),
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),  -- NULL tylko przy stanie początkowym
  wycofano TEXT,
  powod_wycofania TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL)),
  CHECK (rodzaj <> 'stan_poczatkowy' OR (uchwala_id IS NULL AND zmiana_gr > 0 AND wpisano IS NOT NULL)),
  CHECK ((obliczenie_id IS NULL) = (rodzaj = 'stan_poczatkowy')),
  CHECK ((nominal_umorzony_gr IS NULL) = (rodzaj <> 'umorzenie'))
) STRICT;

CREATE TRIGGER trg_zmiana_kapitalu_usun BEFORE DELETE ON zmiana_kapitalu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
