-- Migracja 0102: odpowiedź „matka pobiera zasiłek dla bezrobotnych” przy podwyższeniu zasiłku macierzyńskiego.
--
-- `pobiera_zasilek_dla_bezrobotnych` (311, 319, 327, art. 17c ust. 6 ustawy o świadczeniach rodzinnych, t.j.
-- Dz.U. 2026 poz. 1240): program pyta o to, gdy liczy podwyższenie z art. 31 ust. 3a ustawy zasiłkowej (Dz.U. 2026
-- poz. 854). Kolumna wypełnia się tylko przy tych kodach; NULL dla pozostałych i dla wierszy sprzed migracji,
-- a wiersz z podwyższeniem bez odpowiedzi nie powstaje (usługa odmawia przed zapisem).
--
-- Kolumnę dodaje ALTER, bez przebudowy tabeli, tak jak w 0100.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN pobiera_zasilek_dla_bezrobotnych INTEGER
    CHECK (pobiera_zasilek_dla_bezrobotnych IS NULL OR pobiera_zasilek_dla_bezrobotnych IN (0, 1));

COMMIT;
