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

COMMIT;
