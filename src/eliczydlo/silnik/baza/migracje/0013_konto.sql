-- Plan kont. Baza pilnuje formatu numeru, nazwy i wartości rodzaju, strony salda oraz `w_dniu`. Dziedziczenie po syntetyce pilnuje usługa.
CREATE TABLE konto (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numer TEXT NOT NULL UNIQUE CHECK (numer GLOB '[0-8][0-9][0-9]*' AND numer NOT GLOB '*.' AND instr(numer,'..') = 0),
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('BILANSOWE','WYNIKOWE','POZABILANSOWE')),
  typ_salda TEXT NOT NULL CHECK (typ_salda IN ('WN','MA','DWUSTRONNE')),
  nadrzedne_id INTEGER REFERENCES konto (id),
  znacznik_jpk TEXT,
  w_dniu INTEGER NOT NULL CHECK (w_dniu IN (0,1)),
  wycofano TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((nadrzedne_id IS NULL) = (instr(numer,'.') = 0))) STRICT;
CREATE TRIGGER trg_konto_usun BEFORE DELETE ON konto
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
