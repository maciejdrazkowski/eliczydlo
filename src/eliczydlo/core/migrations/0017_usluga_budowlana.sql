-- Migracja 0017: znacznik usługi budowlanej.
--
-- Moment powstania obowiązku podatkowego w VAT zależy od tego, CZY dana
-- faktura dokumentuje usługę budowlaną lub budowlano-montażową:
--
--   * usługa budowlana na rzecz podatnika — obowiązek z chwilą
--     WYSTAWIENIA faktury (art. 19a ust. 5 pkt 3 lit. a ustawy o VAT),
--     nie później niż 30. dnia od wykonania (art. 19a ust. 7 w zw. z
--     art. 106i ust. 3 pkt 1),
--   * pozostałe usługi — zasada ogólna, chwila wykonania (art. 19a
--     ust. 1).
--
-- Znacznik jest OSOBNY od `zalacznik_15` na pozycjach faktury, mimo że
-- oba dotyczą robót budowlanych. Załącznik nr 15 wyznacza obowiązkowy
-- mechanizm podzielonej płatności i obejmuje także towary oraz usługi,
-- które nie są usługami budowlanymi w rozumieniu art. 19a. Zlepienie
-- tych dwóch pojęć w jedną kolumnę dawałoby poprawny wynik do
-- pierwszej faktury, która ma tylko jedno z nich.
--
-- Wartość domyślna 0 jest bezpieczna wstecz: dla faktur sprzed tej
-- migracji obowiązuje zasada ogólna, czyli dokładnie to, co program
-- robił do tej pory. Żaden zapisany wcześniej okres się nie zmienia.

ALTER TABLE faktura_sprzedazy
    ADD COLUMN usluga_budowlana INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_budowlana IN (0, 1));
