-- Dane porównawcze sprawozdania wpisane ręcznie, gdy poprzedni rok obrotowy nie jest w programie.
-- Kwota ma znak pozycji, nie strony konta. Zmiana idzie wycofaniem czynnego wiersza i nowym wierszem.
CREATE TABLE sprawozdanie_porownawcze (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  okres_obrotowy_id INTEGER NOT NULL REFERENCES okres_obrotowy (id),
  pozycja TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL,
  wycofano TEXT,
  utworzono TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX uq_sprawozdanie_porownawcze ON sprawozdanie_porownawcze (okres_obrotowy_id, pozycja) WHERE wycofano IS NULL;
CREATE TRIGGER trg_sprawozdanie_porownawcze_usun BEFORE DELETE ON sprawozdanie_porownawcze
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
