-- Rodzaj sprzedaży w limicie zwolnienia (art. 113 ust. 1 i 2). Decyzja: oznaczenie to osobny wpis, a cofnięcie to wpis z `cofa_id`, bez kasowania.
-- Wskazuje fakturę sprzedaży albo wpis ewidencji VAT, nigdy oba naraz; pole dotyczy tylko wpisu.
CREATE TABLE vat_sprzedaz_rodzaj (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  faktura_sprzedazy_id INTEGER,
  vat_wpis_id INTEGER,
  pole TEXT CHECK (pole IS NULL OR trim(pole) <> ''),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('sprzedaz_krajowa','sprzedaz_do_ue','eksport','zwolniona_przedmiotowo','zwolniona_nieruchomosci_finanse_ubezpieczenia','zwolniona_pomocnicza','srodek_trwaly','odleglosc_poza_krajem','import_na_odleglosc_poza_krajem','przemieszczenie_wlasnych_towarow_ue')),
  cofa_id INTEGER UNIQUE REFERENCES vat_sprzedaz_rodzaj (id),
  powod_cofniecia TEXT CHECK (powod_cofniecia IS NULL OR trim(powod_cofniecia) <> ''),
  utworzono TEXT NOT NULL,
  CHECK ((faktura_sprzedazy_id IS NULL) <> (vat_wpis_id IS NULL)),
  CHECK ((vat_wpis_id IS NULL) = (pole IS NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;
CREATE TRIGGER trg_vat_sprzedaz_rodzaj_zmiana BEFORE UPDATE ON vat_sprzedaz_rodzaj
WHEN NEW.id IS NOT OLD.id OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.vat_wpis_id IS NOT OLD.vat_wpis_id OR NEW.pole IS NOT OLD.pole OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_sprzedaz_rodzaj_usun BEFORE DELETE ON vat_sprzedaz_rodzaj
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_vat_sprzedaz_rodzaj_podmiana_wstaw BEFORE INSERT ON vat_sprzedaz_rodzaj
WHEN EXISTS (SELECT 1 FROM vat_sprzedaz_rodzaj p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_sprzedaz_rodzaj_podmiana_zmiana BEFORE UPDATE ON vat_sprzedaz_rodzaj
WHEN EXISTS (SELECT 1 FROM vat_sprzedaz_rodzaj p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_vat_sprzedaz_rodzaj_cofa BEFORE INSERT ON vat_sprzedaz_rodzaj
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM vat_sprzedaz_rodzaj o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_vat_sprzedaz_rodzaj_czynny BEFORE INSERT ON vat_sprzedaz_rodzaj
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM vat_sprzedaz_rodzaj s WHERE s.faktura_sprzedazy_id IS NEW.faktura_sprzedazy_id AND s.vat_wpis_id IS NEW.vat_wpis_id AND s.pole IS NEW.pole AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM vat_sprzedaz_rodzaj c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
