-- Migracja 0144: import usług spoza KSeF — dzień obowiązku podatkowego, dwa kursy NBP
-- i zwolnienie u usługodawcy (art. 17 ust. 1k ustawy o VAT od 1.01.2027).
-- Kurs w `kurs_nbp`/`tabela_nbp` to kurs kosztu PIT (dzień przed wystawieniem, art. 11a
-- ustawy o PIT). Kurs VAT (`kurs_vat`/`tabela_vat`) to kurs z dnia przed obowiązkiem
-- podatkowym (art. 31a ust. 1 ustawy o VAT); mogą się różnić, bo obowiązek to wcześniejsza
-- z dat wykonania i zapłaty (art. 19a ust. 1 i 8). Stare wiersze zostają z NULL.

BEGIN;

-- Kolumnę `data_wykonania` dodaje wcześniejsza migracja 0121 (zakup z KSeF).
ALTER TABLE faktura_zakupu ADD COLUMN data_obowiazku TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN kurs_vat TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN tabela_vat TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN netto_vat_pln TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN usluga_zwolniona INTEGER
    CHECK (usluga_zwolniona IS NULL OR usluga_zwolniona IN (0, 1));

COMMIT;
