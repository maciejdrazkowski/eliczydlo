-- Migracja 0100: dwa pola z ustawy zasiłkowej w `nieobecnosc_zus_rsa`, które usługa musi zapamiętać.
--
-- 1. `dziecko_do_2_lat` (312, art. 34 zdanie drugie, Dz.U. 2026 poz. 854): wyjątek z art. 34 dotyczy
--    opieki nad chorym dzieckiem w wieku do 2 lat mimo innych członków gospodarstwa. Pole wypełnia się
--    tylko wtedy, gdy ten wyjątek jest podstawą zasiłku; NULL dla pozostałych przypadków.
-- 2. `wniosek_30a_data` (311 i 319 z `wariant_wniosku = 'art_30a'`, art. 30a ust. 1): data złożenia
--    wniosku w terminie, czyli oświadczenie wołającego. NULL dla pozostałych wariantów.
--
-- Kolumny dodaje ALTER, bez przebudowy tabeli. Wiersze sprzed migracji dostają NULL, a żadna reguła
-- z nich tych pól nie wymaga.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN dziecko_do_2_lat INTEGER
    CHECK (dziecko_do_2_lat IS NULL OR dziecko_do_2_lat IN (0, 1));

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN wniosek_30a_data TEXT
    CHECK (wniosek_30a_data IS NULL OR date(wniosek_30a_data) IS wniosek_30a_data);

COMMIT;
