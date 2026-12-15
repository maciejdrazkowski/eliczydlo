-- Migracja 0130: data deklaracji rezygnacji z PPK w umowie placowej.
--
-- Uczestnik PPK może złożyć pisemną deklarację rezygnacji (art. 23 ust. 2 ustawy o PPK). Po niej
-- wpłat nie ma, a podmiot zatrudniający ma informować uczestnika o ponownym zapisie co 4 lata
-- do ostatniego dnia lutego (art. 23 ust. 5-6). Data deklaracji jest dowodem dla tej informacji.
-- Data występuje wyłącznie przy `ppk = 'nie_uczestniczy'`. Rezygnacja nie dostaje własnej wartości
-- `ppk`: CHECK tej kolumny wymagałby przebudowy `umowa_placowa`, na którą wskazują klucze obce
-- innych tabel.

BEGIN;

ALTER TABLE umowa_placowa ADD COLUMN ppk_rezygnacja TEXT
    CHECK (ppk_rezygnacja IS NULL
           OR (ppk = 'nie_uczestniczy' AND date(ppk_rezygnacja) IS ppk_rezygnacja));

COMMIT;
