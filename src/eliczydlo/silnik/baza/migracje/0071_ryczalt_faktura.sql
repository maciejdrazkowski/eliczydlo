-- Wpis przychodu może wskazywać fakturę i zapłatę; NULL = wpis ręczny albo wpis, który nie wynika z zapłaty.
ALTER TABLE ryczalt_przychod ADD COLUMN faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id);
ALTER TABLE ryczalt_przychod ADD COLUMN zaplata_id INTEGER REFERENCES zaplata (id);

-- Wyzwalacze ryczalt_przychod: zdjęcie wzorcowych z 0014 i wklejenie wyniku wyzwalacze() z nowymi kolumnami.
DROP TRIGGER trg_ryczalt_przychod_dopinane_nr_ksef;
DROP TRIGGER trg_ryczalt_przychod_dopinane_kontrahent_kraj;
DROP TRIGGER trg_ryczalt_przychod_dopinane_kontrahent_numer;
DROP TRIGGER trg_ryczalt_przychod_dopinane_bez_kontrahenta;
DROP TRIGGER trg_ryczalt_przychod_zmiana;
DROP TRIGGER trg_ryczalt_przychod_usun;
DROP TRIGGER trg_ryczalt_przychod_storno;
DROP TRIGGER trg_ryczalt_przychod_podmiana_wstaw;
DROP TRIGGER trg_ryczalt_przychod_podmiana_zmiana;
DROP TRIGGER trg_ryczalt_przychod_zamkniety;

CREATE TRIGGER trg_ryczalt_przychod_dopinane_nr_ksef BEFORE UPDATE OF nr_ksef ON ryczalt_przychod
WHEN OLD.nr_ksef IS NOT NULL AND NEW.nr_ksef IS NOT OLD.nr_ksef
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_dopinane_kontrahent_kraj BEFORE UPDATE OF kontrahent_kraj ON ryczalt_przychod
WHEN OLD.kontrahent_kraj IS NOT NULL AND NEW.kontrahent_kraj IS NOT OLD.kontrahent_kraj
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_dopinane_kontrahent_numer BEFORE UPDATE OF kontrahent_numer ON ryczalt_przychod
WHEN OLD.kontrahent_numer IS NOT NULL AND NEW.kontrahent_numer IS NOT OLD.kontrahent_numer
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_dopinane_bez_kontrahenta BEFORE UPDATE OF bez_kontrahenta ON ryczalt_przychod
WHEN OLD.bez_kontrahenta IS NOT NULL AND NEW.bez_kontrahenta IS NOT OLD.bez_kontrahenta
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_zmiana BEFORE UPDATE ON ryczalt_przychod
WHEN NEW.id IS NOT OLD.id OR NEW.data_wpisu IS NOT OLD.data_wpisu OR NEW.data_uzyskania IS NOT OLD.data_uzyskania OR NEW.numer_dowodu IS NOT OLD.numer_dowodu OR NEW.rodzaj_wpisu IS NOT OLD.rodzaj_wpisu OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.punkt IS NOT OLD.punkt OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.podmiot_powiazany IS NOT OLD.podmiot_powiazany OR NEW.dotyczy_id IS NOT OLD.dotyczy_id OR NEW.punkt_reszty IS NOT OLD.punkt_reszty OR NEW.stawka_przeniesiona IS NOT OLD.stawka_przeniesiona OR NEW.data_otrzymania IS NOT OLD.data_otrzymania OR NEW.uwagi IS NOT OLD.uwagi OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.faktura_sprzedazy_id IS NOT OLD.faktura_sprzedazy_id OR NEW.zaplata_id IS NOT OLD.zaplata_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ryczalt_przychod_usun BEFORE DELETE ON ryczalt_przychod
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_ryczalt_przychod_storno BEFORE INSERT ON ryczalt_przychod
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM ryczalt_przychod o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_ryczalt_przychod_podmiana_wstaw BEFORE INSERT ON ryczalt_przychod
WHEN EXISTS (SELECT 1 FROM ryczalt_przychod p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ryczalt_przychod_podmiana_zmiana BEFORE UPDATE ON ryczalt_przychod
WHEN EXISTS (SELECT 1 FROM ryczalt_przychod p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_ryczalt_przychod_zamkniety BEFORE INSERT ON ryczalt_przychod
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('ryczalt') AND z.cofa_id IS NULL
    AND NEW.data_uzyskania BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;

CREATE INDEX ix_ryczalt_przychod_faktura_sprzedazy ON ryczalt_przychod (faktura_sprzedazy_id);
