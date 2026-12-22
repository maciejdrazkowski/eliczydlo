-- Migracja 0336: pola nagłówka faktury sprzedaży, które przerwany szkic nie zapisywał.
--
-- Kreator przy wznowieniu wypełnia formularz z tego, co zapisano w `faktura_sprzedazy` przed wysyłką
-- (`faktury.wystaw`). Miejsce wystawienia, termin płatności, rozliczenie przez nabywcę, numer VAT UE
-- ostatniego i kraj zwolnienia SME nie miały kolumn, więc wznowienie wstawiało dzisiejsze albo puste
-- wartości. NULL w starych wierszach znaczy „nie zapisano”, a nie „brak”: wznowienie wtedy to pokazuje
-- i nie uzupełnia pola zgadywaniem.

ALTER TABLE faktura_sprzedazy ADD COLUMN miejsce_wystawienia TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN termin_platnosci TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN nabywca_rozlicza_podatek TEXT
    CHECK (nabywca_rozlicza_podatek IS NULL OR nabywca_rozlicza_podatek IN ('tak', 'nie'));
ALTER TABLE faktura_sprzedazy ADD COLUMN vat_ue_ostatni TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN zwolnienie_sme_kraj TEXT;
