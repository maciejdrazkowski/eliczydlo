-- Pojazdy VAT (art. 86a i 90b ustawy o VAT). Kartoteka pojazdu: jeden wiersz na samochód, niezależnie od statusu VAT i od faktury.
CREATE TABLE vat_pojazd (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nr_rejestracyjny TEXT CHECK (nr_rejestracyjny IS NULL OR trim(nr_rejestracyjny) <> ''),  -- NULL: stary program go nie znał
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  prywatny INTEGER NOT NULL CHECK (prywatny IN (0,1)),
  podstawa_pelnego TEXT NOT NULL CHECK (podstawa_pelnego IN ('brak','ewidencja','konstrukcja','dziesiec_osob','odprzedaz_najem')),
  pierwszy_wydatek TEXT CHECK (pierwszy_wydatek IS NULL OR date(pierwszy_wydatek) IS pierwszy_wydatek),
  data_vat26 TEXT CHECK (data_vat26 IS NULL OR date(data_vat26) IS data_vat26),
  wycofano TEXT,                                                                            -- NULL = czynny
  utworzono TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX uq_vat_pojazd_nr_rejestracyjny ON vat_pojazd (nr_rejestracyjny) WHERE wycofano IS NULL;

-- Powiązanie faktury zakupu z pojazdem. `nabycie` to zakup pojazdu, `wydatek` to kolejny wydatek na ten sam pojazd.
-- Bez REFERENCES na faktura_zakupu: tabela faktur powstaje w module faktury, a jej wiersz sprawdza usługa.
CREATE TABLE vat_pojazd_faktura (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pojazd_id INTEGER NOT NULL REFERENCES vat_pojazd (id),
  faktura_zakupu_id INTEGER NOT NULL UNIQUE,
  rodzaj_wiersza TEXT NOT NULL CHECK (rodzaj_wiersza IN ('nabycie','wydatek')),
  udzial TEXT NOT NULL CHECK (udzial IN ('0.5','1')),
  utworzono TEXT NOT NULL) STRICT;

-- Zmiana przeznaczenia pojazdu (art. 90b). Decyzja: cofnięcie to osobny wiersz z `cofa_id`, a zmiana zostaje.
-- Bez REFERENCES na faktura_zakupu, tak jak w vat_pojazd_faktura.
CREATE TABLE vat_zmiana_przeznaczenia (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  faktura_zakupu_id INTEGER NOT NULL,
  data_zmiany TEXT NOT NULL CHECK (date(data_zmiany) IS data_zmiany),
  prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne','czesciowe','brak')),
  proporcja TEXT NOT NULL,
  podstawa_pelnego TEXT NOT NULL CHECK (podstawa_pelnego IN ('brak','ewidencja','konstrukcja','dziesiec_osob','odprzedaz_najem')),
  data_vat26 TEXT CHECK (data_vat26 IS NULL OR date(data_vat26) IS data_vat26),
  cofa_id INTEGER UNIQUE REFERENCES vat_zmiana_przeznaczenia (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_vat_pojazd_usun BEFORE DELETE ON vat_pojazd
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;

CREATE TRIGGER trg_vat_pojazd_faktura_usun BEFORE DELETE ON vat_pojazd_faktura
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;

CREATE TRIGGER trg_vat_zmiana_przeznaczenia_zmiana BEFORE UPDATE ON vat_zmiana_przeznaczenia
WHEN NEW.id IS NOT OLD.id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.data_zmiany IS NOT OLD.data_zmiany OR NEW.prawo_do_odliczenia IS NOT OLD.prawo_do_odliczenia OR NEW.proporcja IS NOT OLD.proporcja OR NEW.podstawa_pelnego IS NOT OLD.podstawa_pelnego OR NEW.data_vat26 IS NOT OLD.data_vat26 OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_zmiana_przeznaczenia_usun BEFORE DELETE ON vat_zmiana_przeznaczenia
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_zmiana_przeznaczenia_podmiana_wstaw BEFORE INSERT ON vat_zmiana_przeznaczenia
WHEN EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_zmiana_przeznaczenia_podmiana_zmiana BEFORE UPDATE ON vat_zmiana_przeznaczenia
WHEN EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_zmiana_przeznaczenia_cofa BEFORE INSERT ON vat_zmiana_przeznaczenia
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM vat_zmiana_przeznaczenia o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
