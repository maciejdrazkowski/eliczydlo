-- Informacje o dochodach z PIT-11, PIT-11A i PIT-40A. Kwoty w groszach. Poprawka to wycofanie i nowy wpis,
-- więc wiersz nie zmienia się po zapisie poza `wycofano`, które zostawia go w bazie.
CREATE TABLE informacja_pit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rok INTEGER NOT NULL CHECK (rok >= 2000),
  osoba_id INTEGER REFERENCES osoba (id),   -- NULL = właściciel JDG
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('PIT-11','PIT-11A','PIT-40A')),
  platnik_nazwa TEXT NOT NULL CHECK (trim(platnik_nazwa) <> ''), platnik_nip TEXT NOT NULL CHECK (length(platnik_nip) = 10),
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('stosunek_pracy','dzialalnosc_osobista','emerytura_renta','inne_zrodla')),
  przychod_gr INTEGER NOT NULL CHECK (przychod_gr >= 0), koszty_gr INTEGER NOT NULL CHECK (koszty_gr >= 0),
  zaliczka_gr INTEGER NOT NULL CHECK (zaliczka_gr >= 0), skladki_spoleczne_gr INTEGER NOT NULL CHECK (skladki_spoleczne_gr >= 0),
  zwolnione_gr INTEGER CHECK (zwolnione_gr >= 0 AND zwolnione_gr <= przychod_gr),   -- część przychod_gr; NULL = brak odpowiedzi
  uwagi TEXT, wycofano TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE INDEX ix_informacja_pit_rok ON informacja_pit (rok, osoba_id, zrodlo);
CREATE TRIGGER trg_informacja_pit_usun BEFORE DELETE ON informacja_pit
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
