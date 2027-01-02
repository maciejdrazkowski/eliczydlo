-- Zawiązanie spółki z o.o.: dane umowy, wpisu i zgłoszenia oraz okno siedziby i sądu spółki.
-- Wyzwalacze wzorcowe są wynikiem wyzwalacze() z klasy każdej tabeli.
CREATE TABLE zawiazanie_spolki (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  umowa_id INTEGER NOT NULL REFERENCES zdarzenie_podmiotu (id),
  przedmiot TEXT NOT NULL,
  czas_oznaczony INTEGER NOT NULL CHECK (czas_oznaczony IN (0,1)), czas_trwania TEXT,
  zgloszono TEXT CHECK (zgloszono IS NULL OR date(zgloszono) IS zgloszono),
  podpisali_wszyscy INTEGER CHECK (podpisali_wszyscy IN (0,1)),
  odmowa_prawomocna TEXT CHECK (odmowa_prawomocna IS NULL OR date(odmowa_prawomocna) IS odmowa_prawomocna),
  wklady_wniesione TEXT CHECK (wklady_wniesione IS NULL OR date(wklady_wniesione) IS wklady_wniesione),
  oswiadczenie TEXT CHECK (oswiadczenie IS NULL OR date(oswiadczenie) IS oswiadczenie),
  oswiadczenie_dolaczono INTEGER CHECK (oswiadczenie_dolaczono IS NULL OR oswiadczenie_dolaczono IN (0,1)),
  wycofano TEXT, utworzono TEXT NOT NULL,
  CHECK (czas_oznaczony = 0 OR czas_trwania IS NOT NULL)) STRICT;
CREATE UNIQUE INDEX uq_zawiazanie_spolki_umowa ON zawiazanie_spolki (umowa_id) WHERE wycofano IS NULL;
CREATE TABLE dane_spolki (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  od TEXT NOT NULL CHECK (date(od) IS od), "do" TEXT CHECK ("do" IS NULL OR date("do") IS "do"),
  siedziba TEXT NOT NULL,
  sad TEXT,
  wklady_niewniesione INTEGER NOT NULL CHECK (wklady_niewniesione IN (0,1)),
  grupa_spolek TEXT,
  utworzono TEXT NOT NULL) STRICT;

CREATE TRIGGER trg_zawiazanie_spolki_usun BEFORE DELETE ON zawiazanie_spolki
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_dane_spolki_usun BEFORE DELETE ON dane_spolki
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_dane_spolki_okno_wstaw BEFORE INSERT ON dane_spolki
WHEN EXISTS (SELECT 1 FROM dane_spolki p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_dane_spolki_okno_zmiana BEFORE UPDATE ON dane_spolki
WHEN EXISTS (SELECT 1 FROM dane_spolki p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
