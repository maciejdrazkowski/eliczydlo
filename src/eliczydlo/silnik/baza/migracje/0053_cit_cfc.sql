-- Zagraniczna jednostka kontrolowana, art. 24a ustawy o CIT. Czynna jest jedna jednostka o nazwie, kraju i roku od.
-- Cofnięcie to osobny wiersz z `cofa_id`, a cofnięty zostaje. Ułamki trzymamy tekstem, bo baza nie ma ułamków w groszach.
CREATE TABLE cit_cfc_rok (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nazwa TEXT NOT NULL CHECK (trim(nazwa) <> ''),
  kraj TEXT NOT NULL CHECK (trim(kraj) <> ''),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  panstwo TEXT NOT NULL CHECK (panstwo IN ('szkodliwe','bez_wymiany_informacji','pozostale')),
  udzial TEXT NOT NULL CHECK (CAST(udzial AS REAL) BETWEEN 0 AND 1),
  kontrola_faktyczna INTEGER NOT NULL CHECK (kontrola_faktyczna IN (0,1)),
  przychody_gr INTEGER NOT NULL,
  przychody_pasywne_gr INTEGER NOT NULL,
  podatek_zaplacony_gr INTEGER NOT NULL,
  podatek_polski_hipotetyczny_gr INTEGER NOT NULL,
  aktywa_gr INTEGER NOT NULL,
  aktywa_pasywne_gr INTEGER NOT NULL,
  aktywa_do_proporcji_gr INTEGER NOT NULL,
  dochod_gr INTEGER NOT NULL,
  koszty_zatrudnienia_gr INTEGER NOT NULL,
  umorzenie_gr INTEGER NOT NULL,
  przychody_od_niepowiazanych_gr INTEGER NOT NULL,
  istotna_dzialalnosc_ue INTEGER NOT NULL CHECK (istotna_dzialalnosc_ue IN (0,1)),
  udzial_w_zysku TEXT NOT NULL CHECK (CAST(udzial_w_zysku AS REAL) BETWEEN 0 AND 1),
  dni_kontroli INTEGER NOT NULL CHECK (dni_kontroli >= 0),
  dni_roku INTEGER NOT NULL CHECK (dni_roku > 0),
  liczba_podatnikow INTEGER NOT NULL CHECK (liczba_podatnikow >= 1),
  udzial_wykazany INTEGER NOT NULL CHECK (udzial_wykazany IN (0,1)),
  udzial_dowiedziony TEXT CHECK (udzial_dowiedziony IS NULL OR CAST(udzial_dowiedziony AS REAL) BETWEEN 0 AND 1),
  dywidenda_gr INTEGER NOT NULL,
  dochod_ze_zbycia_gr INTEGER NOT NULL,
  podatek_zagraniczny_gr INTEGER NOT NULL,
  podatek_jednostki_zaleznej_gr INTEGER NOT NULL,
  cofa_id INTEGER UNIQUE REFERENCES cit_cfc_rok (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_cit_cfc_rok_zmiana BEFORE UPDATE ON cit_cfc_rok
WHEN NEW.id IS NOT OLD.id OR NEW.nazwa IS NOT OLD.nazwa OR NEW.kraj IS NOT OLD.kraj OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.panstwo IS NOT OLD.panstwo OR NEW.udzial IS NOT OLD.udzial OR NEW.kontrola_faktyczna IS NOT OLD.kontrola_faktyczna OR NEW.przychody_gr IS NOT OLD.przychody_gr OR NEW.przychody_pasywne_gr IS NOT OLD.przychody_pasywne_gr OR NEW.podatek_zaplacony_gr IS NOT OLD.podatek_zaplacony_gr OR NEW.podatek_polski_hipotetyczny_gr IS NOT OLD.podatek_polski_hipotetyczny_gr OR NEW.aktywa_gr IS NOT OLD.aktywa_gr OR NEW.aktywa_pasywne_gr IS NOT OLD.aktywa_pasywne_gr OR NEW.aktywa_do_proporcji_gr IS NOT OLD.aktywa_do_proporcji_gr OR NEW.dochod_gr IS NOT OLD.dochod_gr OR NEW.koszty_zatrudnienia_gr IS NOT OLD.koszty_zatrudnienia_gr OR NEW.umorzenie_gr IS NOT OLD.umorzenie_gr OR NEW.przychody_od_niepowiazanych_gr IS NOT OLD.przychody_od_niepowiazanych_gr OR NEW.istotna_dzialalnosc_ue IS NOT OLD.istotna_dzialalnosc_ue OR NEW.udzial_w_zysku IS NOT OLD.udzial_w_zysku OR NEW.dni_kontroli IS NOT OLD.dni_kontroli OR NEW.dni_roku IS NOT OLD.dni_roku OR NEW.liczba_podatnikow IS NOT OLD.liczba_podatnikow OR NEW.udzial_wykazany IS NOT OLD.udzial_wykazany OR NEW.udzial_dowiedziony IS NOT OLD.udzial_dowiedziony OR NEW.dywidenda_gr IS NOT OLD.dywidenda_gr OR NEW.dochod_ze_zbycia_gr IS NOT OLD.dochod_ze_zbycia_gr OR NEW.podatek_zagraniczny_gr IS NOT OLD.podatek_zagraniczny_gr OR NEW.podatek_jednostki_zaleznej_gr IS NOT OLD.podatek_jednostki_zaleznej_gr OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_cfc_rok_usun BEFORE DELETE ON cit_cfc_rok
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_cfc_rok_podmiana_wstaw BEFORE INSERT ON cit_cfc_rok
WHEN EXISTS (SELECT 1 FROM cit_cfc_rok p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_cfc_rok_podmiana_zmiana BEFORE UPDATE ON cit_cfc_rok
WHEN EXISTS (SELECT 1 FROM cit_cfc_rok p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_cfc_rok_cofa BEFORE INSERT ON cit_cfc_rok
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_cfc_rok o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_cit_cfc_rok_czynny BEFORE INSERT ON cit_cfc_rok
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_cfc_rok s WHERE s.nazwa IS NEW.nazwa AND s.kraj IS NEW.kraj AND s.od IS NEW.od AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_cfc_rok c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
