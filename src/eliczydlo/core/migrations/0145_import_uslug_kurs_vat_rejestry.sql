-- Migracja 0145: kurs VAT z dnia przed obowiązkiem podatkowym zapisany obok wierszy
-- importu usług w obu stronach rejestru VAT (zob. 0144 dla kursu kosztu PIT).
-- Wiersze sprzed migracji (także z KSeF) zostają z NULL.

BEGIN;

ALTER TABLE rejestr_vat_import_uslug ADD COLUMN kurs_vat TEXT;
ALTER TABLE rejestr_vat_import_uslug ADD COLUMN tabela_vat TEXT;
ALTER TABLE rejestr_vat_zakup ADD COLUMN kurs_vat TEXT;
ALTER TABLE rejestr_vat_zakup ADD COLUMN tabela_vat TEXT;

COMMIT;
