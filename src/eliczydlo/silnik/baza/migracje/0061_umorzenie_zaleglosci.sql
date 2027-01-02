-- Umorzenia zaległości (art. 67a § 1 pkt 3 OP). Kartoteka: wycofanie to znacznik `wycofano`, nie usunięcie.
-- Jeden okres może mieć kilka czynnych umorzeń, bo umorzenie bywa częściowe.
CREATE TABLE umorzenie_zaleglosci (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zobowiazanie TEXT NOT NULL CHECK (zobowiazanie IN ('vat','zaliczka-pit','doplata-zeznania','zaliczka-cit','cit-roczny',
    'skladka-zdrowotna','zus-dra','ryczalt','ryczalt-roczny','pit4','pcc','cit-ryczalt','cit-budynki','cit-exit','cit-zrodlo','cit-wyplaty')),
  okres TEXT NOT NULL CHECK (length(okres) IN (4,7)),
  osoba_id INTEGER REFERENCES osoba (id),
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('decyzja','milczaco')),
  skutek TEXT NOT NULL CHECK (date(skutek) IS skutek),
  naleznosc_gr INTEGER NOT NULL CHECK (naleznosc_gr >= 0), odsetki_gr INTEGER NOT NULL CHECK (odsetki_gr >= 0),
  uwagi TEXT, wycofano TEXT, powod_wycofania TEXT, utworzono TEXT NOT NULL,
  CHECK (naleznosc_gr + odsetki_gr > 0),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;

-- Wyzwalacz kartoteki: wpis się nie usuwa.
CREATE TRIGGER trg_umorzenie_zaleglosci_usun BEFORE DELETE ON umorzenie_zaleglosci
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
