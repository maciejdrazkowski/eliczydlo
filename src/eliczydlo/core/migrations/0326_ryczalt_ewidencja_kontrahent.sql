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

-- Szablon cykliczny niesie odpowiedzi na znaczniki JST i GV (FA(3) `Podmiot2`) oraz ich Podmiot3, tak jak
-- formularz faktury. POWÓD: plan z szablonu nie może zgadywać tych znaczników (reguła 5 AGENTS.md), a bez kolumn
-- szablon nie miał, skąd je wziąć. Stare szablony dostają NULL = brak odpowiedzi: wystawienie z nich odmawia przed
-- numerem i wskazuje, gdzie odpowiedź uzupełnić.
--
-- `jst` i `gv`: 1 = tak, 0 = nie, NULL = brak odpowiedzi. Kolumny NIP i nazwa wypełnia się tylko przy „tak”.
-- Rola Podmiot3 nie jest kolumną: XSD ustala ją znacznikiem (8 dla JST, 10 dla GV), więc kolumna
-- dublowałaby znacznik i mogłaby zapisać sprzeczność.

BEGIN;

ALTER TABLE szablon_cykliczny ADD COLUMN jst INTEGER NULL CHECK (jst IN (0, 1));
ALTER TABLE szablon_cykliczny ADD COLUMN jst_nip TEXT NULL
    CHECK (jst_nip IS NULL OR (length(jst_nip) = 10 AND jst_nip NOT GLOB '*[^0-9]*'));
ALTER TABLE szablon_cykliczny ADD COLUMN jst_nazwa TEXT NULL
    CHECK (jst_nazwa IS NULL OR length(jst_nazwa) BETWEEN 1 AND 512);
ALTER TABLE szablon_cykliczny ADD COLUMN gv INTEGER NULL CHECK (gv IN (0, 1));
ALTER TABLE szablon_cykliczny ADD COLUMN gv_nip TEXT NULL
    CHECK (gv_nip IS NULL OR (length(gv_nip) = 10 AND gv_nip NOT GLOB '*[^0-9]*'));
ALTER TABLE szablon_cykliczny ADD COLUMN gv_nazwa TEXT NULL
    CHECK (gv_nazwa IS NULL OR length(gv_nazwa) BETWEEN 1 AND 512);

COMMIT;
