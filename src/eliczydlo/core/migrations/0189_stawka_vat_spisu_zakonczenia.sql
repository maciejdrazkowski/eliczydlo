-- Migracja 0189: stawka VAT pozycji spisu z natury dnia zakończenia działalności.
--
-- POWÓD. Spis z natury na dzień zaprzestania wykonywania czynności opodatkowanych
-- podlega VAT (art. 14 ust. 5 i 8 ustawy o VAT): podstawą jest cena nabycia każdego
-- towaru, a podatek liczy się według stawki właściwej dla tego towaru. Pozycja spisu
-- nie niosła dotąd stawki, więc P_33 nie miał z czego powstać. Kolumna jest pusta dla
-- wszystkich dotychczasowych pozycji i dla spisu na 31.12. Wypełnia ją wyłącznie
-- zapis spisu z dnia zakończenia (`kpir.model.zapisz_pozycje_remanentu`).

ALTER TABLE pozycja_remanentu ADD COLUMN stawka_vat TEXT
    CHECK (stawka_vat IN ('23', '8', '5', '0', 'zw'));
