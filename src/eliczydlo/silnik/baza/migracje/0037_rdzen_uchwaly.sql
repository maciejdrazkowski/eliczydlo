-- Uchwały wspólników: wynik reguły, głosy i dzień wpisu do księgi protokołów. Cofnięcie dopisuje wiersz z `cofa_id`.
-- Wyzwalacze wzorcowe są wynikiem wyzwalacze() z klasy każdej tabeli.
CREATE TABLE uchwala_wspolnikow (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zatwierdzenie_sprawozdania','absolutorium','podzial_zysku','pokrycie_straty','doplaty','zwrot_doplat','podwyzszenie_kapitalu','obnizenie_kapitalu','umorzenie_udzialow','zmiana_umowy','istotna_zmiana_przedmiotu','zbycie_przedsiebiorstwa','rozwiazanie_spolki','dalsze_istnienie','pelnomocnik_do_umowy_z_zarzadem','nabycie_art_229','zgoda_art_230','powolanie_zarzadu','odwolanie_zarzadu','bez_zgromadzenia_zawieszenie','inna')),
  tryb TEXT NOT NULL CHECK (tryb IN ('zgromadzenie','pisemna_zgoda','glosowanie_pisemne','wzorzec_s24')),
  forma TEXT NOT NULL CHECK (forma IN ('zwykla','notarialna','wzorzec')),
  tresc TEXT NOT NULL,
  bilans TEXT CHECK (bilans IS NULL OR date(bilans) IS bilans),
  kwota_gr INTEGER,
  glosy_za INTEGER CHECK (glosy_za IS NULL OR glosy_za >= 0),
  glosy_przeciw INTEGER CHECK (glosy_przeciw IS NULL OR glosy_przeciw >= 0),
  glosy_wstrzymane INTEGER CHECK (glosy_wstrzymane IS NULL OR glosy_wstrzymane >= 0),
  glosy_wylaczone INTEGER NOT NULL CHECK (glosy_wylaczone >= 0),
  wszyscy_zgodzili INTEGER CHECK (wszyscy_zgodzili IN (0,1)),
  wszyscy_glosowali INTEGER CHECK (wszyscy_glosowali IN (0,1)),
  zmienia_umowe INTEGER CHECK (zmienia_umowe IN (0,1)),
  zwieksza_swiadczenia INTEGER NOT NULL CHECK (zwieksza_swiadczenia IN (0,1)),
  zgoda_dotyczonych INTEGER CHECK (zgoda_dotyczonych IN (0,1)),
  strata_art_233 INTEGER NOT NULL CHECK (strata_art_233 IN (0,1)),
  umowa_licznik INTEGER CHECK (umowa_licznik IS NULL OR umowa_licznik > 0),
  umowa_mianownik INTEGER CHECK (umowa_mianownik IS NULL OR umowa_mianownik > 0),
  podjeta INTEGER NOT NULL CHECK (podjeta IN (0,1)),
  wpisano_do_ksiegi TEXT CHECK (wpisano_do_ksiegi IS NULL OR date(wpisano_do_ksiegi) IS wpisano_do_ksiegi),
  obliczenie_id INTEGER NOT NULL REFERENCES obliczenie_zapisane (id),
  cofa_id INTEGER UNIQUE REFERENCES uchwala_wspolnikow (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)),
  CHECK (rodzaj <> 'podzial_zysku' OR kwota_gr > 0),
  CHECK (rodzaj NOT IN ('zatwierdzenie_sprawozdania','absolutorium','podzial_zysku','pokrycie_straty','bez_zgromadzenia_zawieszenie') OR bilans IS NOT NULL),
  CHECK ((tryb = 'pisemna_zgoda') = (glosy_za IS NULL AND glosy_przeciw IS NULL AND glosy_wstrzymane IS NULL))
) STRICT;

CREATE TRIGGER trg_uchwala_wspolnikow_dopinane_wpisano_do_ksiegi BEFORE UPDATE OF wpisano_do_ksiegi ON uchwala_wspolnikow
WHEN OLD.wpisano_do_ksiegi IS NOT NULL AND NEW.wpisano_do_ksiegi IS NOT OLD.wpisano_do_ksiegi
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_uchwala_wspolnikow_zmiana BEFORE UPDATE ON uchwala_wspolnikow
WHEN NEW.id IS NOT OLD.id OR NEW.dzien IS NOT OLD.dzien OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.tryb IS NOT OLD.tryb OR NEW.forma IS NOT OLD.forma OR NEW.tresc IS NOT OLD.tresc OR NEW.bilans IS NOT OLD.bilans OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.glosy_za IS NOT OLD.glosy_za OR NEW.glosy_przeciw IS NOT OLD.glosy_przeciw OR NEW.glosy_wstrzymane IS NOT OLD.glosy_wstrzymane OR NEW.glosy_wylaczone IS NOT OLD.glosy_wylaczone OR NEW.wszyscy_zgodzili IS NOT OLD.wszyscy_zgodzili OR NEW.wszyscy_glosowali IS NOT OLD.wszyscy_glosowali OR NEW.zmienia_umowe IS NOT OLD.zmienia_umowe OR NEW.zwieksza_swiadczenia IS NOT OLD.zwieksza_swiadczenia OR NEW.zgoda_dotyczonych IS NOT OLD.zgoda_dotyczonych OR NEW.strata_art_233 IS NOT OLD.strata_art_233 OR NEW.umowa_licznik IS NOT OLD.umowa_licznik OR NEW.umowa_mianownik IS NOT OLD.umowa_mianownik OR NEW.podjeta IS NOT OLD.podjeta OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_uchwala_wspolnikow_usun BEFORE DELETE ON uchwala_wspolnikow
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_uchwala_wspolnikow_podmiana_wstaw BEFORE INSERT ON uchwala_wspolnikow
WHEN EXISTS (SELECT 1 FROM uchwala_wspolnikow p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_uchwala_wspolnikow_podmiana_zmiana BEFORE UPDATE ON uchwala_wspolnikow
WHEN EXISTS (SELECT 1 FROM uchwala_wspolnikow p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_uchwala_wspolnikow_cofa BEFORE INSERT ON uchwala_wspolnikow
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM uchwala_wspolnikow o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
