-- Migracja 0501: kurs faktury pierwotnej zapisany na korekcie zakupu w walucie.
--
-- Korekta KOR albo KOR_ROZ w walucie przelicza się po kursie faktury pierwotnej (art. 31b ust. 1 ustawy o VAT).
-- Przy księgowaniu program zapisuje ten kurs na korekcie, żeby jej VAT i koszt nie zależały od tego, czy faktura
-- pierwotna nadal jest w programie. Korekta zaksięgowana przed tą migracją nie ma tych kolumn: liczy się po własnym
-- kursie, jak przed zmianą, i nie wymaga faktury pierwotnej.
--
-- Kolumny są TEXT NULL, bo kursy trzyma się tekstem tak jak `kurs_nbp` i `kurs_vat`. `oryginal_data_kursu` to dzień
-- tabeli kursu VAT (art. 31a ustawy o VAT); kurs PIT ma własną tabelę w `oryginal_tabela_pit`.

BEGIN;

ALTER TABLE faktura_zakupu ADD COLUMN oryginal_kurs_pit TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN oryginal_tabela_pit TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN oryginal_kurs_vat TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN oryginal_tabela_vat TEXT;
ALTER TABLE faktura_zakupu ADD COLUMN oryginal_data_kursu TEXT;

COMMIT;
