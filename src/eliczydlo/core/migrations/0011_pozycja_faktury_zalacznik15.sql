-- Migracja 0011: — zachowanie znacznika "towar
-- lub usługa z załącznika nr 15" per pozycja faktury sprzedaży.
--
-- `faktury.wystaw.wystaw` liczy P_18A (MPP obowiązkowy) z
-- `PozycjaFaktury.zalacznik_15` w chwili wystawienia, ale nigdy nie
-- zapisywał tego znacznika do `pozycja_faktury_sprzedazy` — więc
-- wznowienie przerwanego szkicu (: "obsługa
-- przerwanego szkicu") nie miało skąd odtworzyć tę decyzję podatnika.
--
-- Domyślnie 0 (nie z załącznika 15) — zgodnie z zasadą "znacznik przy
-- pozycji jest jawnym wyborem użytkownika, nigdy wartością domyślną"
--: wiersze zapisane PRZED tą migracją
-- dostają 0 jako punkt startowy, nie zgadywanie; wznowiony szkic
-- pokazuje to w kreatorze, użytkownik musi zaznaczyć świadomie ponownie.

ALTER TABLE pozycja_faktury_sprzedazy
    ADD COLUMN zalacznik_15 INTEGER NOT NULL DEFAULT 0 CHECK (zalacznik_15 IN (0, 1));
