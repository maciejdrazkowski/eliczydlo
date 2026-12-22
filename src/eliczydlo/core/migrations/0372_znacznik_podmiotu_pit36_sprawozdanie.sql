-- Migracja 0372: wyzwalacze znacznika podmiotu dla tabel, które dostały `entity_id` bez wyzwalacza.
--
-- POWÓD. Migracje 0094, 0120, 0173, 0175, 0186, 0188, 0196 i 0218 dodają tabele z kolumną
-- `entity_id TEXT NOT NULL DEFAULT ''`, ale żadna nie ma wyzwalacza `AFTER INSERT`, który
-- uzupełnia znacznik. Wiersz zapisany bez tej kolumny (np. ulga PIT-36 z `podatki/pit36_ulgi.py`
-- albo podpis sprawozdania) zostaje z pustym znacznikiem, a po scaleniu baz nie da się go
-- przypisać do podmiotu. Reguła z migracji 0211: każdy wiersz niesie `entity_id`.
--
-- Wyzwalacze są jak w 0016 i 0280: uzupełniają znacznik tylko wtedy, gdy kod go nie podał
-- i gdy baza ma właściciela. Wiersze sprzed tej migracji dostają właściciela tą samą regułą.

BEGIN;

CREATE TRIGGER IF NOT EXISTS trg_dekret_pomocniczy_faktury_entity_id
AFTER INSERT ON dekret_pomocniczy_faktury
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dekret_pomocniczy_faktury
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zly_dlug_cit_entity_id
AFTER INSERT ON zly_dlug_cit
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zly_dlug_cit
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zeznanie_pit36_dane_entity_id
AFTER INSERT ON zeznanie_pit36_dane
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit36_dane
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zeznanie_pit36_dziecko_entity_id
AFTER INSERT ON zeznanie_pit36_dziecko
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit36_dziecko
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zeznanie_pit36_ikze_wplata_entity_id
AFTER INSERT ON zeznanie_pit36_ikze_wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit36_ikze_wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zeznanie_pit36_darowizna_entity_id
AFTER INSERT ON zeznanie_pit36_darowizna
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit36_darowizna
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_zeznanie_pit36_internet_entity_id
AFTER INSERT ON zeznanie_pit36_internet
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit36_internet
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_sprawozdanie_zatrudnienie_entity_id
AFTER INSERT ON sprawozdanie_zatrudnienie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sprawozdanie_zatrudnienie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_sprawozdanie_podpis_entity_id
AFTER INSERT ON sprawozdanie_podpis
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sprawozdanie_podpis
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_sprawozdanie_czlonek_zarzadu_entity_id
AFTER INSERT ON sprawozdanie_czlonek_zarzadu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sprawozdanie_czlonek_zarzadu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER IF NOT EXISTS trg_sprawozdanie_teksty_entity_id
AFTER INSERT ON sprawozdanie_teksty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sprawozdanie_teksty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wiersze sprzed migracji: ten sam właściciel, który wszedł przez wyzwalacz.
UPDATE dekret_pomocniczy_faktury SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE zly_dlug_cit SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE zeznanie_pit36_dane SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE zeznanie_pit36_dziecko SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE zeznanie_pit36_ikze_wplata SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE zeznanie_pit36_darowizna SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE zeznanie_pit36_internet SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE sprawozdanie_zatrudnienie SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE sprawozdanie_podpis SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE sprawozdanie_czlonek_zarzadu SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);
UPDATE sprawozdanie_teksty SET entity_id = (SELECT entity_id FROM podmiot)
 WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);

COMMIT;
