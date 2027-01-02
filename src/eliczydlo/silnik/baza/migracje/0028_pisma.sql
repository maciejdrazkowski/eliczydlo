-- Pisma organów i odpowiedzi na nie. Kartoteka: pismo i jego odpowiedź to dwa wiersze, a cofnięcie to znacznik `wycofano`, nie usunięcie.
CREATE TABLE pismo_organu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kierunek TEXT NOT NULL CHECK (kierunek IN ('od_organu','do_organu')),
  nadawca TEXT CHECK (nadawca IN ('KAS','ZUS','INNY_ORGAN')),
  organ TEXT NOT NULL CHECK (trim(organ) <> ''),
  znak TEXT NOT NULL CHECK (trim(znak) <> ''),
  sposob TEXT NOT NULL,
  data_zdarzenia TEXT NOT NULL CHECK (date(data_zdarzenia) IS data_zdarzenia),
  data_odebrania TEXT CHECK (data_odebrania IS NULL OR (date(data_odebrania) IS data_odebrania AND data_odebrania >= data_zdarzenia)),
  automatyczne INTEGER NOT NULL DEFAULT 0 CHECK (automatyczne IN (0,1)),
  obowiazek_konta INTEGER NOT NULL DEFAULT 0 CHECK (obowiazek_konta IN (0,1)),
  dowod_otrzymania TEXT CHECK (dowod_otrzymania IS NULL OR date(dowod_otrzymania) IS dowod_otrzymania),
  dotarlo TEXT CHECK (dotarlo IS NULL OR date(dotarlo) IS dotarlo),
  termin_jednostka TEXT CHECK (termin_jednostka IN ('dni','miesiace')),
  termin_liczba INTEGER CHECK (termin_liczba > 0),
  odpowiedz_na_id INTEGER REFERENCES pismo_organu (id),
  zalatwiono TEXT,
  powod_zalatwienia TEXT,
  wycofano TEXT,
  powod_wycofania TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((kierunek = 'od_organu') = (nadawca IS NOT NULL)),
  CHECK ((termin_jednostka IS NULL) = (termin_liczba IS NULL)),
  CHECK ((zalatwiono IS NULL) = (powod_zalatwienia IS NULL)),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL)),
  CHECK (dowod_otrzymania IS NULL OR sposob = 'e_doreczenia'),
  CHECK ((kierunek = 'od_organu' AND sposob IN ('do_rak','awizo','odmowa_przyjecia','e_doreczenie','e_us') AND odpowiedz_na_id IS NULL
      AND dowod_otrzymania IS NULL AND dotarlo IS NULL)
    OR (kierunek = 'do_organu' AND sposob IN ('e_us','e_doreczenia','poczta_polska','poczta_ue','poczta_poza_ue','konsulat','urzad','kurier')
      AND odpowiedz_na_id IS NOT NULL AND termin_liczba IS NULL AND data_odebrania IS NULL))) STRICT;
CREATE UNIQUE INDEX ux_pismo_odpowiedz ON pismo_organu (odpowiedz_na_id) WHERE odpowiedz_na_id IS NOT NULL AND wycofano IS NULL;
CREATE TRIGGER trg_pismo_organu_usun BEFORE DELETE ON pismo_organu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
