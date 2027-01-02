-- Ewidencja odpadów wytworzonych w roku, podstawa obowiązków i sprawozdania BDO. Wycofany wpis zostaje, a czynny jest jeden na rok i kod.
CREATE TABLE odpad_roczny (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
  kod TEXT NOT NULL CHECK (kod GLOB '[0-9][0-9] [0-9][0-9] [0-9][0-9]'),
  niebezpieczny INTEGER NOT NULL CHECK (niebezpieczny IN (0,1)),
  komunalny INTEGER NOT NULL CHECK (komunalny IN (0,1)),
  masa_kg TEXT NOT NULL,                                 -- masa w kilogramach jako tekst liczby Decimal
  wycofano TEXT,                                         -- NULL = wpis czynny
  utworzono TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX uq_odpad_roczny_rok_kod ON odpad_roczny (rok, kod) WHERE wycofano IS NULL;

CREATE TRIGGER trg_odpad_roczny_usun BEFORE DELETE ON odpad_roczny
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
