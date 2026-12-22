-- Kolumny 5-7 wzoru ewidencji przychodów (rozporządzenie MF z 6.09.2025, Dz. U. poz. 1294, obowiązuje od
-- 1.01.2026): numer identyfikujący fakturę w KSeF (K_5), kod kraju (K_6) i identyfikator podatkowy kontrahenta
-- (K_7). Dowód wewnętrzny i raport fiskalny nie mają kontrahenta, więc tam kolumn się nie wypełnia.
--
-- `bez_kontrahenta` = 1 znaczy dowód wewnętrzny albo raport fiskalny, 0 znaczy wpis z kontrahentem, a NULL znaczy,
-- że właściciel jeszcze nie wskazał, który to wpis. Program tego nie zgaduje: wpis z 2026 r. bez deklaracji nie
-- wchodzi do JPK_EWP. Stare wpisy dostają NULL i uzupełnia się je poleceniem `ryczalt przychod kontrahent`.
--
-- Wpisy sprzed migracji nie zmieniają się poza tymi kolumnami, a wyzwalacze tabeli dotyczą tylko wstawiania.

BEGIN;

ALTER TABLE ryczalt_przychod ADD COLUMN nr_ksef TEXT NULL;
ALTER TABLE ryczalt_przychod ADD COLUMN kontrahent_kraj TEXT NULL;
ALTER TABLE ryczalt_przychod ADD COLUMN kontrahent_id TEXT NULL;
ALTER TABLE ryczalt_przychod ADD COLUMN bez_kontrahenta INTEGER NULL CHECK (bez_kontrahenta IN (0, 1));

COMMIT;
