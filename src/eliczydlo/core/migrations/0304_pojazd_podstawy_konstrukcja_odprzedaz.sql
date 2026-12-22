-- Migracja 0304 (W04): dwie kolejne podstawy pełnego odliczenia z pojazdu (art. 86a ustawy o VAT),
-- których program dotąd nie przyjmował.
-- 1. `konstrukcja_wyklucza_prywatne`: art. 86a ust. 4 pkt 2 i ust. 9 (pojazdy z ust. 9 spełniające
--    wymóg ust. 10 pkt 1, czyli badanie dodatkowe i zaświadczenie stacji kontroli).
-- 2. `odprzedaz_najem_bez_ewidencji`: art. 86a ust. 5 pkt 1 (pojazd przeznaczony wyłącznie do
--    odprzedaży albo do najmu, dzierżawy, leasingu, gdy to przedmiot działalności podatnika).
-- Wiersze sprzed migracji dostają 0: były wpisane tylko z przewozem 10 osób albo ewidencją.
-- Schemat nie pilnuje, że udział 1 ma podstawę; sprawdza to usługa `uslugi.korekty_vat`.
ALTER TABLE rejestr_vat_pojazd ADD COLUMN konstrukcja_wyklucza_prywatne INTEGER NOT NULL DEFAULT 0
    CHECK (konstrukcja_wyklucza_prywatne IN (0, 1));
ALTER TABLE rejestr_vat_pojazd ADD COLUMN odprzedaz_najem_bez_ewidencji INTEGER NOT NULL DEFAULT 0
    CHECK (odprzedaz_najem_bez_ewidencji IN (0, 1));

-- Runda 5 (C098#8): skrót SHA-256 pliku, który bramka przyjęła. Usługa wysyłki odmawia drugiej wysyłki
-- tego samego pliku na tym samym środowisku. Wiersze sprzed migracji mają NULL (skrótu nie ma skąd wziąć).
ALTER TABLE jpk_v7m_wysylka ADD COLUMN skrot_pliku TEXT;
ALTER TABLE jpk_v7k_wysylka ADD COLUMN skrot_pliku TEXT;
