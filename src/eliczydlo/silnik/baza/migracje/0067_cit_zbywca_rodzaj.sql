-- Rodzaj zbywcy udziałów: podmiot (art. 26aa ustawy o CIT) albo osoba fizyczna (art. 41 ust. 4f do 4h ustawy o PIT).
-- Stare wiersze dotyczą podmiotów, bo tylko taką zaliczkę program dotąd liczył, więc domyślna wartość jest prawdziwa.
ALTER TABLE cit_udzialy_zbycie ADD COLUMN rodzaj_zbywcy TEXT NOT NULL DEFAULT 'podmiot'
  CHECK (rodzaj_zbywcy IN ('podmiot', 'osoba_fizyczna'));

-- ADD COLUMN wyzwalaczy nie zmienia, więc stare zdejmuje się i wkleja wynik wyzwalacze() z nową kolumną.
DROP TRIGGER trg_cit_udzialy_zbycie_zmiana;
DROP TRIGGER trg_cit_udzialy_zbycie_usun;
DROP TRIGGER trg_cit_udzialy_zbycie_podmiana_wstaw;
DROP TRIGGER trg_cit_udzialy_zbycie_podmiana_zmiana;
DROP TRIGGER trg_cit_udzialy_zbycie_cofa;
CREATE TRIGGER trg_cit_udzialy_zbycie_zmiana BEFORE UPDATE ON cit_udzialy_zbycie
WHEN NEW.id IS NOT OLD.id OR NEW.zbywca IS NOT OLD.zbywca OR NEW.zbywca_zagraniczny IS NOT OLD.zbywca_zagraniczny OR NEW.dzien IS NOT OLD.dzien OR NEW.udzial IS NOT OLD.udzial OR NEW.dochod_gr IS NOT OLD.dochod_gr OR NEW.wartosc_rynkowa_gr IS NOT OLD.wartosc_rynkowa_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono OR NEW.rodzaj_zbywcy IS NOT OLD.rodzaj_zbywcy
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_udzialy_zbycie_usun BEFORE DELETE ON cit_udzialy_zbycie
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_udzialy_zbycie_podmiana_wstaw BEFORE INSERT ON cit_udzialy_zbycie
WHEN EXISTS (SELECT 1 FROM cit_udzialy_zbycie p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_udzialy_zbycie_podmiana_zmiana BEFORE UPDATE ON cit_udzialy_zbycie
WHEN EXISTS (SELECT 1 FROM cit_udzialy_zbycie p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_udzialy_zbycie_cofa BEFORE INSERT ON cit_udzialy_zbycie
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_udzialy_zbycie o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
