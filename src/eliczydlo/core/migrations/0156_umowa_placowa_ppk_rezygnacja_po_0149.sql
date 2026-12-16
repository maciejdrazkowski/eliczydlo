-- Migracja 0156: przywraca kolumnę umowa_placowa.ppk_rezygnacja zgubioną przez 0149.
--
-- 0130 dodaje `ppk_rezygnacja` (deklaracja rezygnacji z PPK, art. 23 ust. 2 ustawy o PPK).
-- 0149 przebudowuje `umowa_placowa` przez CREATE nowej tabeli, INSERT ... SELECT z wymienionymi
-- kolumnami i DROP starej, a jej lista nie zawiera `ppk_rezygnacja`. Na świeżej bazie kolumna
-- znika, a każdy INSERT umowy pada z „no column named ppk_rezygnacja”. Migracje 0130 i 0149 zostają
-- bez zmian; ta dopisuje kolumnę z tym samym ograniczeniem co 0130. Indeks i wyzwalacze tabeli
-- przeżyły przebudowę bez zmian (sprawdzone porównaniem schematu przed i po 0149).
-- Produkcja (wdrożona 48745232) nie ma ani 0130, ani 0149, więc nie ma tam danych do odtworzenia.

BEGIN;

ALTER TABLE umowa_placowa ADD COLUMN ppk_rezygnacja TEXT
    CHECK (ppk_rezygnacja IS NULL
           OR (ppk = 'nie_uczestniczy' AND date(ppk_rezygnacja) IS ppk_rezygnacja));

COMMIT;
