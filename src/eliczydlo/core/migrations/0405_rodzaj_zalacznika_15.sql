-- Migracja 0405: rodzaj towar/usługa z załącznika nr 15 na pozycji faktury sprzedaży i w kartotece.
--
-- Bramka kwartalnego JPK_V7K (art. 99 ust. 3a pkt 2 ustawy o VAT) liczy próg tylko z dostaw towarów z tego
-- załącznika. Wiersze sprzed tej migracji zostają NULL: bramka ich nie zgaduje, tylko traktuje zachowawczo
-- (jako możliwe towary). Migracja 0305 w tej postaci co w `scal-08`, więc oba pola dochodzą tutaj.

BEGIN;

-- Rodzaj pozycji z załącznika nr 15 na sprzedaży: towar (1), usługa (0) albo nie podano (NULL).
ALTER TABLE pozycja_faktury_sprzedazy
    ADD COLUMN towar_zal15 INTEGER CHECK (towar_zal15 IS NULL OR towar_zal15 IN (0, 1));

-- Rodzaj pozycji z załącznika nr 15 w kartotece: ten sam znacznik co na pozycji faktury. Definicja
-- przechodzi tą drogą do szablonu, planu i faktury; brak wartości (NULL) to „nie podano”, a nie domyślny towar.
ALTER TABLE pozycja_kartoteki
    ADD COLUMN towar_zal15 INTEGER CHECK (towar_zal15 IS NULL OR towar_zal15 IN (0, 1));

COMMIT;
