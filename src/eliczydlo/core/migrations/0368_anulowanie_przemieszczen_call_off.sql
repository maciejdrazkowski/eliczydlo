-- Migracja 0368: anulowanie przemieszczeń i magazynu call-off (gałąź W68, uwaga R006#1).
-- Przemieszczenie, wysyłka call-off i zdarzenie wysyłki miały tylko INSERT: błędna kwota albo podwójny
-- wpis szły do JPK_V7M i VAT-UE na stałe. Anulowany wiersz zostaje z numerem (numer się nie zwalnia),
-- a JPK, VAT-UE, limit zwolnienia i zaległości go pomijają. Wiersze sprzed migracji mają NULL, tak jak
-- przy `rejestr_vat_wewnetrzny` (0275, część 3).

BEGIN;

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

ALTER TABLE rejestr_vat_call_off ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

ALTER TABLE rejestr_vat_call_off_zdarzenie ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

-- Wyłączenie z art. 13 ust. 4 (uwagi R006#6 i R006#7): opis i ilość towaru to dane identyfikacji z art. 109 ust. 9
-- pkt 1 ustawy o VAT. `wylaczenie_id` wskazuje wyłączenie, z którego powstało WDT dnia ustania (art. 13 ust. 5 i
-- art. 20 ust. 4). Wyłączenia zapisane przed migracją mają NULL w opisie i ilości (program ich nie zgaduje).
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN opis TEXT
    CHECK (opis IS NULL OR length(trim(opis)) > 0);

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN ilosc TEXT
    CHECK (ilosc IS NULL OR length(trim(ilosc)) > 0);

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN wylaczenie_id INTEGER REFERENCES rejestr_vat_przemieszczenie (id);

-- Ewidencja magazynu call-off (uwaga R006#11): adres magazynu, opis i ilość towaru (art. 109 ust. 11c ustawy
-- o VAT, art. 54a ust. 1 rozporządzenia 282/2011). Wysyłki zapisane przed migracją mają NULL: program ich nie uzupełnia.
ALTER TABLE rejestr_vat_call_off ADD COLUMN adres_magazynu TEXT
    CHECK (adres_magazynu IS NULL OR length(trim(adres_magazynu)) > 0);

ALTER TABLE rejestr_vat_call_off ADD COLUMN opis TEXT
    CHECK (opis IS NULL OR length(trim(opis)) > 0);

ALTER TABLE rejestr_vat_call_off ADD COLUMN ilosc TEXT
    CHECK (ilosc IS NULL OR length(trim(ilosc)) > 0);

COMMIT;
