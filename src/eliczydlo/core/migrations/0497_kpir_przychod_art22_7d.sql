-- Nadwyżka zmniejszenia kosztu ponad koszty miesiąca, która weszła do kol. 10 w chwili księgowania (art. 22 ust. 7d
-- ustawy o PIT). Zamknięcie miesiąca sumuje tę kolumnę i wyrównuje ją z kosztami, które miesiąc ma w chwili zamknięcia.
-- NULL: wpisy sprzed tej migracji i zwykłe wpisy bez korekty. Nie da się z nich odtworzyć nadwyżki, więc zamknięcie ich
-- nie wyrównuje.
ALTER TABLE kpir_wpis ADD COLUMN przychod_art22_7d TEXT;
