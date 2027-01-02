-- Wnioski o interpretację indywidualną. Kartoteka: wniosek zmienia się przez dziennik, a cofnięcie to znacznik `wycofano`, nie usunięcie.
CREATE TABLE interpretacja_indywidualna (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  znak TEXT NOT NULL CHECK (trim(znak) <> ''),
  zakres TEXT NOT NULL CHECK (trim(zakres) <> ''),
  zlozono TEXT NOT NULL CHECK (date(zlozono) IS zlozono),
  -- NULL znaczy, że organ otrzymał wniosek w dniu złożenia
  otrzymano TEXT CHECK (otrzymano IS NULL OR date(otrzymano) IS otrzymano),
  stany_faktyczne INTEGER NOT NULL CHECK (stany_faktyczne >= 1),
  dni_wylaczone INTEGER NOT NULL DEFAULT 0 CHECK (dni_wylaczone BETWEEN 0 AND 366),
  wydano TEXT CHECK (wydano IS NULL OR date(wydano) IS wydano),
  doreczono TEXT CHECK (doreczono IS NULL OR date(doreczono) IS doreczono),
  -- dzień doręczenia zmienionej interpretacji i rozliczenie, od którego zależy okres ochrony
  zmieniono TEXT CHECK (zmieniono IS NULL OR date(zmieniono) IS zmieniono),
  rozliczenie TEXT CHECK (rozliczenie IN ('roczne','kwartalne','miesieczne')),
  zamkniecie TEXT CHECK (zamkniecie IN ('bez_rozpatrzenia','odmowa_wszczecia','wycofany','przyjeta_milczaca')),
  zamknieto TEXT CHECK (zamknieto IS NULL OR date(zamknieto) IS zamknieto),
  wycofano TEXT CHECK (wycofano IS NULL OR date(wycofano) IS wycofano),
  powod_wycofania TEXT,
  utworzono TEXT NOT NULL,
  CHECK (doreczono IS NULL OR doreczono >= zlozono),
  CHECK (wydano IS NULL OR wydano >= zlozono),
  CHECK ((zmieniono IS NULL) = (rozliczenie IS NULL)),
  CHECK (zmieniono IS NULL OR doreczono IS NULL OR zmieniono >= doreczono),
  CHECK ((zamkniecie IS NULL) = (zamknieto IS NULL)),
  CHECK (zamkniecie IS NULL OR doreczono IS NULL),
  CHECK (zamkniecie IS NULL OR zmieniono IS NULL OR zamkniecie = 'przyjeta_milczaca'),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
CREATE TRIGGER trg_interpretacja_indywidualna_usun BEFORE DELETE ON interpretacja_indywidualna
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
