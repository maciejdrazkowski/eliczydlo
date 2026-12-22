-- Migracja 0407: podstawa częściowego odliczenia zakupu i kwota zapłat, na których policzono ulgę na złe długi.
--
-- `podstawa_czesciowego` mówi, skąd wzięła się proporcja przy częściowym prawie do odliczenia:
--   * `art90`               – współczynnik roku poprzedniego (art. 90 ust. 4 ustawy o VAT);
--   * `szacunek_ust8`       – prewspółczynnik szacunkowy podany przez podatnika (art. 90 ust. 8);
--   * `pojazd_86a`          – połowa VAT z pojazdu (art. 86a ust. 1), bez proporcji z art. 90;
--   * `prewspolczynnik_86_2a` – prewspółczynnik z art. 86 ust. 2a (korekta z art. 90c).
-- Korekta roczna art. 91 ust. 1 liczy się tylko z proporcji art. 90. Wiersze sprzed migracji zostają NULL:
-- ich źródła program nie zna, więc idą do wyjaśnień, a nie do kwoty.
--
-- `zaplacone_brutto_do_ulgi` to zapłaty z datą do dnia zastosowania ulgi, z których policzono jej podstawę
-- (art. 89a ust. 1). Zapłata dopisana później z tą datą zmienia podstawę, a porównanie z tą kwotą ją wykrywa.
-- Wiersze sprzed migracji zostają NULL i nie są wtedy porównywane.
ALTER TABLE rejestr_vat_zakup ADD COLUMN podstawa_czesciowego TEXT
    CHECK (podstawa_czesciowego IS NULL OR podstawa_czesciowego IN (
        'art90', 'szacunek_ust8', 'pojazd_86a', 'prewspolczynnik_86_2a'
    ));

ALTER TABLE rejestr_vat_zle_dlugi ADD COLUMN zaplacone_brutto_do_ulgi TEXT;
