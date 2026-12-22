-- Skrót SHA-256 pliku deklaracji zapisany przy próbie wysyłki (C205#9). Po nim program
-- rozpoznaje ponowne wysłanie tego samego pliku na bramkę produkcyjną, zanim powstanie druga próba.
-- Próby sprzed tej migracji mają NULL: dla nich działa odmowa złożenia pierwotnego po przyjęciu
-- (kolumna `wynik`), a nie porównanie skrótu.

ALTER TABLE proba_wysylki_jpk ADD COLUMN sha256_pliku TEXT;
ALTER TABLE proba_wysylki_jpk_v7k ADD COLUMN sha256_pliku TEXT;
