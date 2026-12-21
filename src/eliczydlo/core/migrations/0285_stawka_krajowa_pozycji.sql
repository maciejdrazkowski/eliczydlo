-- Migracja 0285: stawka krajowa dla każdej pozycji dostawy WDT albo eksportu (paczka H01, kontrola G-H01-1).
--
-- Dotychczasowa stawka z migracji 0146 (`stawka_krajowa_wywozu`) była jedna na całą fakturę, więc faktura
-- z towarami o różnych stawkach krajowych nie miała drogi do JPK (art. 42 ust. 12 pkt 1 i 2 ustawy o VAT).
-- Stawka leży teraz na pozycji z kodem `0 WDT` albo `0 EX`.
--
-- Stara stawka faktury jednopozycyjnej przechodzi na jedyną pozycję wywozu bez pytania. Stara stawka faktury
-- z kilkoma pozycjami wywozu przechodzi na każdą z nich, ale z flagą `do_potwierdzenia = 1`: program nie wie,
-- czy jedna stawka pasuje do każdego towaru. Taka dostawa nie wchodzi do JPK i stoi w skrzynce, dopóki
-- właściciel nie wpisze stawki (dla faktury albo dla każdej pozycji), a wpis zdejmuje flagę.
--
-- Pozycje innych stawek (np. 23 % w fakturze eksportowej obok `0 EX`) nie dostają stawki krajowej, więc
-- tabela ich nie obejmuje.

BEGIN;

CREATE TABLE stawka_krajowa_pozycji (
    pozycja_faktury_id INTEGER PRIMARY KEY REFERENCES pozycja_faktury_sprzedazy (id),
    stawka_vat TEXT NOT NULL CHECK (stawka_vat IN ('23', '8', '5')),
    do_potwierdzenia INTEGER NOT NULL DEFAULT 0 CHECK (do_potwierdzenia IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO stawka_krajowa_pozycji (pozycja_faktury_id, stawka_vat, do_potwierdzenia, entity_id)
SELECT p.id,
       s.stawka_vat,
       CASE WHEN (
           SELECT COUNT(*) FROM pozycja_faktury_sprzedazy q
            WHERE q.faktura_id = s.faktura_sprzedazy_id AND q.stawka_vat IN ('0 WDT', '0 EX')
       ) > 1 THEN 1 ELSE 0 END,
       s.entity_id
FROM stawka_krajowa_wywozu s
JOIN pozycja_faktury_sprzedazy p ON p.faktura_id = s.faktura_sprzedazy_id
WHERE p.stawka_vat IN ('0 WDT', '0 EX');

DROP TABLE stawka_krajowa_wywozu;

CREATE TRIGGER trg_stawka_krajowa_pozycji_entity_id
AFTER INSERT ON stawka_krajowa_pozycji
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE stawka_krajowa_pozycji
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
