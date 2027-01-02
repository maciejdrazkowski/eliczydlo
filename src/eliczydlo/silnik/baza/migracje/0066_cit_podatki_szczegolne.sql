-- Koszt na rzecz podmiotu powiązanego do przerzuconych dochodów, art. 24aa. Czynny jest jeden koszt na podmiot i rok,
-- cofnięcie zostaje osobnym wierszem z `cofa_id`. Ułamki trzymamy tekstem, bo baza nie ma ułamków w groszach.
CREATE TABLE cit_koszt_powiazany (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok_od TEXT NOT NULL CHECK (date(rok_od) IS rok_od),
  rok_do TEXT NOT NULL CHECK (date(rok_do) IS rok_do),
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  koszty_gr INTEGER NOT NULL CHECK (koszty_gr >= 0),
  stawka_zagraniczna TEXT NOT NULL CHECK (CAST(stawka_zagraniczna AS REAL) BETWEEN 0 AND 1),
  zwolniony INTEGER NOT NULL CHECK (zwolniony IN (0, 1)),
  udzial_przychodow_od_podatnika TEXT CHECK (udzial_przychodow_od_podatnika IS NULL OR CAST(udzial_przychodow_od_podatnika AS REAL) BETWEEN 0 AND 1),
  udzial_przekazany TEXT NOT NULL CHECK (CAST(udzial_przekazany AS REAL) BETWEEN 0 AND 1),
  dzialalnosc_w_ue INTEGER NOT NULL CHECK (dzialalnosc_w_ue IN (0, 1)),
  raj_lub_bez_wymiany INTEGER NOT NULL CHECK (raj_lub_bez_wymiany IN (0, 1)),
  podatek_u_zrodla_gr INTEGER NOT NULL CHECK (podatek_u_zrodla_gr >= 0),
  cofa_id INTEGER UNIQUE REFERENCES cit_koszt_powiazany (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_koszt_powiazany_zmiana BEFORE UPDATE ON cit_koszt_powiazany
WHEN NEW.id IS NOT OLD.id OR NEW.rok_od IS NOT OLD.rok_od OR NEW.rok_do IS NOT OLD.rok_do OR NEW.nazwa IS NOT OLD.nazwa OR NEW.koszty_gr IS NOT OLD.koszty_gr OR NEW.stawka_zagraniczna IS NOT OLD.stawka_zagraniczna OR NEW.zwolniony IS NOT OLD.zwolniony OR NEW.udzial_przychodow_od_podatnika IS NOT OLD.udzial_przychodow_od_podatnika OR NEW.udzial_przekazany IS NOT OLD.udzial_przekazany OR NEW.dzialalnosc_w_ue IS NOT OLD.dzialalnosc_w_ue OR NEW.raj_lub_bez_wymiany IS NOT OLD.raj_lub_bez_wymiany OR NEW.podatek_u_zrodla_gr IS NOT OLD.podatek_u_zrodla_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_koszt_powiazany_usun BEFORE DELETE ON cit_koszt_powiazany
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_koszt_powiazany_podmiana_wstaw BEFORE INSERT ON cit_koszt_powiazany
WHEN EXISTS (SELECT 1 FROM cit_koszt_powiazany p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_koszt_powiazany_podmiana_zmiana BEFORE UPDATE ON cit_koszt_powiazany
WHEN EXISTS (SELECT 1 FROM cit_koszt_powiazany p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_koszt_powiazany_cofa BEFORE INSERT ON cit_koszt_powiazany
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_koszt_powiazany o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_cit_koszt_powiazany_czynny BEFORE INSERT ON cit_koszt_powiazany
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_koszt_powiazany s WHERE s.nazwa IS NEW.nazwa AND s.rok_od IS NEW.rok_od AND s.rok_do IS NEW.rok_do AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_koszt_powiazany c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;

-- Transakcja zbycia udziałów spółki. Zbywca może mieć kilka transakcji, a każda jest oceniana osobno przy zaliczce.
CREATE TABLE cit_udzialy_zbycie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zbywca TEXT NOT NULL CHECK (trim(zbywca) <> ''),
  zbywca_zagraniczny INTEGER NOT NULL CHECK (zbywca_zagraniczny IN (0, 1)),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  udzial TEXT NOT NULL CHECK (CAST(udzial AS REAL) > 0 AND CAST(udzial AS REAL) <= 1),
  dochod_gr INTEGER CHECK (dochod_gr IS NULL OR dochod_gr >= 0),
  wartosc_rynkowa_gr INTEGER CHECK (wartosc_rynkowa_gr IS NULL OR wartosc_rynkowa_gr >= 0),
  cofa_id INTEGER UNIQUE REFERENCES cit_udzialy_zbycie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_udzialy_zbycie_zmiana BEFORE UPDATE ON cit_udzialy_zbycie
WHEN NEW.id IS NOT OLD.id OR NEW.zbywca IS NOT OLD.zbywca OR NEW.zbywca_zagraniczny IS NOT OLD.zbywca_zagraniczny OR NEW.dzien IS NOT OLD.dzien OR NEW.udzial IS NOT OLD.udzial OR NEW.dochod_gr IS NOT OLD.dochod_gr OR NEW.wartosc_rynkowa_gr IS NOT OLD.wartosc_rynkowa_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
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
