-- Pozycje wydanej informacji VAT-UE: jeden wiersz na kontrahenta, grupę i wpis w deklaracji VAT-UE.
-- Kwoty idą w groszach, a wiersz informacji ma całe złote, więc zaokrąglenie robi wydanie przed zapisem.
CREATE TABLE deklaracja_vat_ue_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, deklaracja_id INTEGER NOT NULL REFERENCES deklaracja (id),
  grupa TEXT NOT NULL CHECK (grupa IN ('wdt','wnt','usluga','call_off')),
  kraj TEXT NOT NULL, nr_kontrahenta TEXT NOT NULL, trojstronna INTEGER NOT NULL CHECK (trojstronna IN (0,1)),
  nr_zastapionego TEXT, powrot INTEGER CHECK (powrot IN (0,1)),   -- tylko call_off
  wartosc_gr INTEGER,                                             -- NULL tylko w call_off
  utworzono TEXT NOT NULL,
  CHECK ((grupa = 'call_off') = (wartosc_gr IS NULL))) STRICT;

-- Wyzwalacze ze wzorca klasy DZIENNIK (niezmienny wpis, bez usuwania). Generuje je wzorce.wyzwalacze().
CREATE TRIGGER trg_deklaracja_vat_ue_pozycja_zmiana BEFORE UPDATE ON deklaracja_vat_ue_pozycja
WHEN NEW.id IS NOT OLD.id OR NEW.deklaracja_id IS NOT OLD.deklaracja_id OR NEW.grupa IS NOT OLD.grupa OR NEW.kraj IS NOT OLD.kraj OR NEW.nr_kontrahenta IS NOT OLD.nr_kontrahenta OR NEW.trojstronna IS NOT OLD.trojstronna OR NEW.nr_zastapionego IS NOT OLD.nr_zastapionego OR NEW.powrot IS NOT OLD.powrot OR NEW.wartosc_gr IS NOT OLD.wartosc_gr OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_deklaracja_vat_ue_pozycja_usun BEFORE DELETE ON deklaracja_vat_ue_pozycja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_deklaracja_vat_ue_pozycja_podmiana_wstaw BEFORE INSERT ON deklaracja_vat_ue_pozycja
WHEN EXISTS (SELECT 1 FROM deklaracja_vat_ue_pozycja p WHERE (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_deklaracja_vat_ue_pozycja_podmiana_zmiana BEFORE UPDATE ON deklaracja_vat_ue_pozycja
WHEN EXISTS (SELECT 1 FROM deklaracja_vat_ue_pozycja p WHERE p.id <> OLD.id AND (p.id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
