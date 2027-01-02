-- Zestawienie miesięczne sprzedaży IOSS (art. 138g ustawy o VAT): pozycja za miesiąc, państwo konsumpcji i stawka tego państwa.
-- Zapis bez pozycji (wzorzec 2): zmiana idzie storno i nowym wpisem, a kwoty w walucie są tekstem z minusem.
-- Wyzwalacze wzorcowe są wynikiem wyzwalacze() z klasy vat_ioss_pozycja w klasy.py.
CREATE TABLE vat_ioss_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT, okres TEXT NOT NULL CHECK (date(okres || '-01') IS okres || '-01'),
  kraj TEXT NOT NULL, stawka TEXT NOT NULL, waluta TEXT NOT NULL, podstawa_wal TEXT NOT NULL, podatek_wal TEXT NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES vat_ioss_pozycja (id), powod_korekty TEXT, utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)), CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_vat_ioss_pozycja_storno ON vat_ioss_pozycja (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE TRIGGER trg_vat_ioss_pozycja_zmiana BEFORE UPDATE ON vat_ioss_pozycja
WHEN NEW.id IS NOT OLD.id OR NEW.okres IS NOT OLD.okres OR NEW.kraj IS NOT OLD.kraj OR NEW.stawka IS NOT OLD.stawka OR NEW.waluta IS NOT OLD.waluta OR NEW.podstawa_wal IS NOT OLD.podstawa_wal OR NEW.podatek_wal IS NOT OLD.podatek_wal OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_ioss_pozycja_usun BEFORE DELETE ON vat_ioss_pozycja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_ioss_pozycja_storno BEFORE INSERT ON vat_ioss_pozycja
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM vat_ioss_pozycja o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.podstawa_wal IS (CASE WHEN trim(o.podstawa_wal, '-0.') = '' THEN o.podstawa_wal WHEN o.podstawa_wal LIKE '-%' THEN substr(o.podstawa_wal, 2) ELSE '-' || o.podstawa_wal END) AND NEW.podatek_wal IS (CASE WHEN trim(o.podatek_wal, '-0.') = '' THEN o.podatek_wal WHEN o.podatek_wal LIKE '-%' THEN substr(o.podatek_wal, 2) ELSE '-' || o.podatek_wal END))
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_vat_ioss_pozycja_podmiana_wstaw BEFORE INSERT ON vat_ioss_pozycja
WHEN EXISTS (SELECT 1 FROM vat_ioss_pozycja p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_ioss_pozycja_podmiana_zmiana BEFORE UPDATE ON vat_ioss_pozycja
WHEN EXISTS (SELECT 1 FROM vat_ioss_pozycja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
