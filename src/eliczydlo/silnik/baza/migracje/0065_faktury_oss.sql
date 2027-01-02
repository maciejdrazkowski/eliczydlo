-- Kraj wysyłki towaru jest tylko przy WSTO, bo tylko towar ma miejsce wysyłki. Bez niego deklaracja nie wie,
-- czy sprzedaż idzie z Polski, więc brak kraju zostaje brakiem pola, a nie domysłem.
-- Oznaczenie OSS albo IOSS na pozycji sprzedaży. Pozycja wystawionej faktury się nie zmienia, więc poprawka
-- jest osobną decyzją: czynna decyzja przesłania kolumny pozycji, a zmiana cofa poprzednią i wpisuje nową.
-- Kolumny stawki i źródła są NULL tylko przy `poza_oss`, bo każda inna deklaracja musi mieć podstawę stawki.
CREATE TABLE faktura_oss_oznaczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pozycja_id INTEGER NOT NULL REFERENCES faktura_sprzedazy_pozycja (id),
  oss_rodzaj TEXT NOT NULL CHECK (oss_rodzaj IN ('wsto','tbe','poza_oss','ioss','ioss_akcyza')),
  oss_stawka TEXT, oss_zrodlo TEXT, oss_kraj_wysylki TEXT,
  cofa_id INTEGER UNIQUE REFERENCES faktura_oss_oznaczenie (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (oss_rodzaj = 'poza_oss' OR (oss_stawka IS NOT NULL AND oss_zrodlo IS NOT NULL)),
  CHECK ((oss_rodzaj = 'wsto') = (oss_kraj_wysylki IS NOT NULL)),
  CHECK (oss_kraj_wysylki IS NULL OR length(oss_kraj_wysylki) = 2),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_faktura_oss_oznaczenie_zmiana BEFORE UPDATE ON faktura_oss_oznaczenie
WHEN NEW.id IS NOT OLD.id OR NEW.pozycja_id IS NOT OLD.pozycja_id OR NEW.oss_rodzaj IS NOT OLD.oss_rodzaj OR NEW.oss_stawka IS NOT OLD.oss_stawka OR NEW.oss_zrodlo IS NOT OLD.oss_zrodlo OR NEW.oss_kraj_wysylki IS NOT OLD.oss_kraj_wysylki OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_oss_oznaczenie_usun BEFORE DELETE ON faktura_oss_oznaczenie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_faktura_oss_oznaczenie_podmiana_wstaw BEFORE INSERT ON faktura_oss_oznaczenie
WHEN EXISTS (SELECT 1 FROM faktura_oss_oznaczenie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_oss_oznaczenie_podmiana_zmiana BEFORE UPDATE ON faktura_oss_oznaczenie
WHEN EXISTS (SELECT 1 FROM faktura_oss_oznaczenie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_faktura_oss_oznaczenie_cofa BEFORE INSERT ON faktura_oss_oznaczenie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM faktura_oss_oznaczenie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_faktura_oss_oznaczenie_czynny BEFORE INSERT ON faktura_oss_oznaczenie
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM faktura_oss_oznaczenie s WHERE s.pozycja_id IS NEW.pozycja_id AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM faktura_oss_oznaczenie c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
