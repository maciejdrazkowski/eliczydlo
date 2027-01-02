-- Pełnomocnictwa i zawiadomienia o ich zakończeniu. Kartoteka: wpis zmienia się przez dziennik, a pomyłkę cofa znacznik `wycofano`, nie usunięcie.
CREATE TABLE pelnomocnictwo (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ogolne', 'szczegolne', 'do_doreczen', 'do_deklaracji', 'ksef')),
  pelnomocnik TEXT NOT NULL CHECK (trim(pelnomocnik) <> ''),
  -- NULL znaczy, że nie podano identyfikatora pełnomocnika
  identyfikator TEXT CHECK (identyfikator IS NULL OR trim(identyfikator) <> ''),
  zawodowy INTEGER NOT NULL DEFAULT 0 CHECK (zawodowy IN (0, 1)),
  zakres TEXT NOT NULL CHECK (trim(zakres) <> ''),
  -- NULL tylko po przeniesieniu ze starego programu, który postaci nie zapisywał
  postac TEXT CHECK (postac IS NULL OR postac IN ('elektroniczna', 'papierowa', 'ustnie_do_protokolu')),
  wplynelo TEXT NOT NULL CHECK (date(wplynelo) IS wplynelo),
  -- NULL znaczy bez końca
  "do" TEXT CHECK ("do" IS NULL OR date("do") IS "do"),
  zakonczenie TEXT CHECK (zakonczenie IS NULL OR zakonczenie IN ('odwolanie', 'wypowiedzenie')),
  oswiadczono TEXT CHECK (oswiadczono IS NULL OR date(oswiadczono) IS oswiadczono),
  koniec_wplynal TEXT CHECK (koniec_wplynal IS NULL OR date(koniec_wplynal) IS koniec_wplynal),
  zwolniony INTEGER NOT NULL DEFAULT 0 CHECK (zwolniony IN (0, 1)),
  numer_crpo TEXT,
  wycofano TEXT CHECK (wycofano IS NULL OR date(wycofano) IS wycofano),
  powod_wycofania TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((zakonczenie IS NULL) = (oswiadczono IS NULL) AND (oswiadczono IS NULL) = (koniec_wplynal IS NULL)),
  CHECK ("do" IS NULL OR "do" >= wplynelo),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
CREATE TRIGGER trg_pelnomocnictwo_usun BEFORE DELETE ON pelnomocnictwo
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
