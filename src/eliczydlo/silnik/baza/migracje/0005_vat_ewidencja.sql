-- Ewidencja VAT: zapis z pozycjami (kwoty i oznaczenia), środki korekty i wpisy z wpłat.
-- Wyzwalacze wzorcowe idą z wzorce.wyzwalacze(); tylko zamknięcie miesiąca dopisano ręcznie,
-- bo wzorzec zamknięcia działa na kolumnę daty, a ewidencja ma miesiąc RRRR-MM.

CREATE TABLE vat_wpis (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('sprzedaz','zakup','raport_kasy','wewnetrzny','wnt','import_towarow','import_uslug','dostawa_art17','przemieszczenie','korekta_naliczonego','zle_dlugi')),
  okres TEXT NOT NULL CHECK (date(okres || '-01') IS okres || '-01'),
  dowod TEXT NOT NULL CHECK (trim(dowod) <> ''),
  data_wystawienia TEXT NOT NULL CHECK (date(data_wystawienia) IS data_wystawienia),
  data_sprzedazy TEXT CHECK (date(data_sprzedazy) IS data_sprzedazy),
  data_obowiazku TEXT CHECK (date(data_obowiazku) IS data_obowiazku),
  data_wplywu TEXT CHECK (date(data_wplywu) IS data_wplywu),
  nr_ksef TEXT,
  off INTEGER NOT NULL CHECK (off IN (0,1)),
  bfk INTEGER NOT NULL CHECK (bfk IN (0,1)),
  typ_dokumentu TEXT,
  faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id),
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  kraj TEXT,
  nr_kontrahenta TEXT,
  nazwa_kontrahenta TEXT,
  waluta TEXT NOT NULL,
  kwota_wal TEXT,
  kurs TEXT,
  tabela_nbp TEXT,
  stawka TEXT,
  wartosc_gr INTEGER,
  ilosc TEXT,
  opis TEXT,
  prawo_do_odliczenia TEXT CHECK (prawo_do_odliczenia IN ('pelne','czesciowe','brak')),
  proporcja TEXT,
  srodek_trwaly INTEGER CHECK (srodek_trwaly IN (0,1)),  -- NULL: sprzedaż, przy której faktura tego nie mówi
  podatek_dokumentu_gr INTEGER,  -- NULL: nie zakup albo wiersz przeniesiony bez tej kwoty
  udzial_pojazdu TEXT,
  kasowa INTEGER NOT NULL CHECK (kasowa IN (0,1)),
  nabywca_czynny INTEGER CHECK (nabywca_czynny IN (0,1)),
  tp INTEGER NOT NULL CHECK (tp IN (0,1)),
  powod_braku_vat TEXT,
  data_powrotu TEXT CHECK (date(data_powrotu) IS data_powrotu),
  call_off_id INTEGER,  -- bez REFERENCES: tabela vat_call_off powstaje w późniejszej migracji
  wylaczenie_id INTEGER REFERENCES vat_wpis (id),
  zaplata_id INTEGER,  -- NULL: wpis nie z wpłaty
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES vat_wpis (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,  -- NULL: roboczy
  utworzono TEXT NOT NULL,
  CHECK (off + bfk + (nr_ksef IS NOT NULL) <= 1),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_vat_wpis_storno ON vat_wpis (koryguje_id) WHERE rodzaj_zapisu = 'storno';

CREATE TABLE vat_wpis_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wpis_id INTEGER NOT NULL REFERENCES vat_wpis (id),
  pole TEXT NOT NULL CHECK (trim(pole) <> ''),
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (wpis_id, pole)
) STRICT;

CREATE TABLE vat_wpis_oznaczenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wpis_id INTEGER NOT NULL REFERENCES vat_wpis (id),
  kod TEXT NOT NULL CHECK (trim(kod) <> ''),
  utworzono TEXT NOT NULL,
  UNIQUE (wpis_id, kod)
) STRICT;

CREATE TABLE vat_srodek_korekty (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
  vat_wpis_id INTEGER REFERENCES vat_wpis (id),
  rok_oddania INTEGER NOT NULL,
  miesiac_oddania INTEGER NOT NULL CHECK (miesiac_oddania BETWEEN 1 AND 12),
  nieruchomosc INTEGER NOT NULL CHECK (nieruchomosc IN (0,1)),
  cofa_id INTEGER UNIQUE REFERENCES vat_srodek_korekty (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((faktura_zakupu_id IS NULL) <> (vat_wpis_id IS NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Miesiąc ewidencji należy do zamkniętego okresu księgi VAT, gdy pierwszy dzień miesiąca leży w oknie zamknięcia.
CREATE TRIGGER trg_vat_wpis_miesiac_zamkniety BEFORE INSERT ON vat_wpis
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('vat') AND z.cofa_id IS NULL
    AND date(NEW.okres || '-01') BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;

CREATE TRIGGER trg_vat_wpis_zmiana BEFORE UPDATE ON vat_wpis
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.okres IS NOT OLD.okres OR NEW.dowod IS NOT OLD.dowod OR NEW.data_wystawienia IS NOT OLD.data_wystawienia OR NEW.data_sprzedazy IS NOT OLD.data_sprzedazy OR NEW.data_obowiazku IS NOT OLD.data_obowiazku OR NEW.data_wplywu IS NOT OLD.data_wplywu OR NEW.nr_ksef IS NOT OLD.nr_ksef OR NEW.off IS NOT OLD.off OR NEW.bfk IS NOT OLD.bfk OR NEW.typ_dokumentu IS NOT OLD.typ_dokumentu OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.kraj IS NOT OLD.kraj OR NEW.nr_kontrahenta IS NOT OLD.nr_kontrahenta OR NEW.nazwa_kontrahenta IS NOT OLD.nazwa_kontrahenta OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.kurs IS NOT OLD.kurs OR NEW.tabela_nbp IS NOT OLD.tabela_nbp OR NEW.stawka IS NOT OLD.stawka OR NEW.wartosc_gr IS NOT OLD.wartosc_gr OR NEW.ilosc IS NOT OLD.ilosc OR NEW.opis IS NOT OLD.opis OR NEW.prawo_do_odliczenia IS NOT OLD.prawo_do_odliczenia OR NEW.proporcja IS NOT OLD.proporcja OR NEW.srodek_trwaly IS NOT OLD.srodek_trwaly OR NEW.podatek_dokumentu_gr IS NOT OLD.podatek_dokumentu_gr OR NEW.udzial_pojazdu IS NOT OLD.udzial_pojazdu OR NEW.kasowa IS NOT OLD.kasowa OR NEW.nabywca_czynny IS NOT OLD.nabywca_czynny OR NEW.tp IS NOT OLD.tp OR NEW.powod_braku_vat IS NOT OLD.powod_braku_vat OR NEW.data_powrotu IS NOT OLD.data_powrotu OR NEW.call_off_id IS NOT OLD.call_off_id OR NEW.wylaczenie_id IS NOT OLD.wylaczenie_id OR NEW.zaplata_id IS NOT OLD.zaplata_id OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego zapisu nie zmienia się. Popraw go storno.'); END;
CREATE TRIGGER trg_vat_wpis_usun BEFORE DELETE ON vat_wpis
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_wpis_wstaw BEFORE INSERT ON vat_wpis
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_vat_wpis_kwota_wstaw BEFORE INSERT ON vat_wpis_kwota
WHEN EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = NEW.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_vat_wpis_kwota_zmiana BEFORE UPDATE ON vat_wpis_kwota
WHEN EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = OLD.wpis_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = NEW.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_vat_wpis_kwota_usun BEFORE DELETE ON vat_wpis_kwota
WHEN EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = OLD.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_vat_wpis_oznaczenie_wstaw BEFORE INSERT ON vat_wpis_oznaczenie
WHEN EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = NEW.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_vat_wpis_oznaczenie_zmiana BEFORE UPDATE ON vat_wpis_oznaczenie
WHEN EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = OLD.wpis_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = NEW.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_vat_wpis_oznaczenie_usun BEFORE DELETE ON vat_wpis_oznaczenie
WHEN EXISTS (SELECT 1 FROM vat_wpis h WHERE h.id = OLD.wpis_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_vat_wpis_storno BEFORE UPDATE OF zatwierdzono ON vat_wpis
WHEN NEW.zatwierdzono IS NOT NULL AND NEW.rodzaj_zapisu = 'storno' AND (
  NOT EXISTS (SELECT 1 FROM vat_wpis o WHERE o.id = NEW.koryguje_id AND o.zatwierdzono IS NOT NULL AND o.rodzaj_zapisu <> 'storno')
  OR EXISTS (SELECT 1 FROM vat_wpis_kwota WHERE wpis_id IN (NEW.id, NEW.koryguje_id) GROUP BY pole HAVING SUM(kwota_gr) <> 0) OR EXISTS (SELECT 1 FROM (SELECT SUM(kwota_gr) AS suma FROM vat_wpis_oznaczenie WHERE wpis_id IN (NEW.id, NEW.koryguje_id)) WHERE suma <> 0))
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zatwierdzonego zapisu do zera.'); END;
CREATE TRIGGER trg_vat_wpis_pusty BEFORE UPDATE OF zatwierdzono ON vat_wpis
WHEN NEW.zatwierdzono IS NOT NULL AND NEW.powod_braku_vat IS NULL AND NOT EXISTS (SELECT 1 FROM vat_wpis_kwota x WHERE x.wpis_id = NEW.id) AND NOT EXISTS (SELECT 1 FROM vat_wpis_oznaczenie x WHERE x.wpis_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_pusty|Zapisu bez pozycji nie zatwierdza się.'); END;
CREATE TRIGGER trg_vat_wpis_podmiana_wstaw BEFORE INSERT ON vat_wpis
WHEN EXISTS (SELECT 1 FROM vat_wpis p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_wpis_podmiana_zmiana BEFORE UPDATE ON vat_wpis
WHEN EXISTS (SELECT 1 FROM vat_wpis p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_wpis_czynny BEFORE INSERT ON vat_wpis
WHEN NEW.rodzaj_zapisu <> 'storno' AND EXISTS (
    SELECT 1 FROM vat_wpis s WHERE s.rodzaj IS NEW.rodzaj AND s.faktura_sprzedazy_id IS NEW.faktura_sprzedazy_id AND s.faktura_zakupu_id IS NEW.faktura_zakupu_id AND s.nr_kontrahenta IS NEW.nr_kontrahenta AND s.dowod IS NEW.dowod AND s.stawka IS NEW.stawka AND s.okres IS NEW.okres AND s.data_obowiazku IS NEW.data_obowiazku AND s.zaplata_id IS NEW.zaplata_id AND s.srodek_trwaly IS NEW.srodek_trwaly AND s.rodzaj_zapisu <> 'storno'
    AND NOT EXISTS (SELECT 1 FROM vat_wpis c WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno'))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_vat_srodek_korekty_zmiana BEFORE UPDATE ON vat_srodek_korekty
WHEN NEW.id IS NOT OLD.id OR NEW.faktura_zakupu_id IS NOT OLD.faktura_zakupu_id OR NEW.vat_wpis_id IS NOT OLD.vat_wpis_id OR NEW.rok_oddania IS NOT OLD.rok_oddania OR NEW.miesiac_oddania IS NOT OLD.miesiac_oddania OR NEW.nieruchomosc IS NOT OLD.nieruchomosc OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_srodek_korekty_usun BEFORE DELETE ON vat_srodek_korekty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_srodek_korekty_podmiana_wstaw BEFORE INSERT ON vat_srodek_korekty
WHEN EXISTS (SELECT 1 FROM vat_srodek_korekty p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_srodek_korekty_podmiana_zmiana BEFORE UPDATE ON vat_srodek_korekty
WHEN EXISTS (SELECT 1 FROM vat_srodek_korekty p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_srodek_korekty_cofa BEFORE INSERT ON vat_srodek_korekty
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM vat_srodek_korekty o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
