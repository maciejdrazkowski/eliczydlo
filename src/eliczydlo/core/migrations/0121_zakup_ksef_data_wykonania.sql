-- Migracja 0121: data dokonania dostawy albo wykonania usługi faktury zakupu z KSeF.
--
-- POWÓD. Okres odliczenia VAT zakupu z KSeF to późniejszy z miesiąca wpływu
-- (dzień nadania numeru KSeF, art. 106na ust. 3) i miesiąca wykonania
-- (art. 86 ust. 10 i 10b pkt 1 ustawy o VAT). Wykonanie jest w XML jako P_6
-- albo jako koniec OkresFa (P_6_Do). Bez zapisu w bazie rejestr musiałby czytać
-- plik XML przy każdym zasilaniu.
--
-- Wartość wypełnia `ksef/pull.py` przy odbiorze. NULL znaczy, że w XML nie było
-- P_6 ani OkresFa: wtedy FA(3) przyjmuje datę wykonania równą dacie wystawienia.
-- Wiersze sprzed tej migracji zostają z NULL i dostają ten sam wybór.

BEGIN;

ALTER TABLE faktura_zakupu ADD COLUMN data_wykonania TEXT;

COMMIT;
