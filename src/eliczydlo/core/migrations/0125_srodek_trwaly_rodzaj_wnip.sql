-- Migracja 0125: rodzaj WNiP według art. 22m ust. 1 ustawy o PIT.
--
-- Najkrótszy okres odpisów od wartości niematerialnej i prawnej zależy od rodzaju składnika
-- (licencje na programy i prawa autorskie 24 miesiące, licencje na filmy i emisję 24,
-- zakończone prace rozwojowe 12, pozostałe 60). Bez tej kolumny program nie wie, który okres
-- sprawdzić, a stawka WNiP podana przy przyjęciu nie ma czego zweryfikować.
--
-- Kolumna dodana przez ALTER: istniejące wiersze dostają NULL, czyli brak rodzaju, bez zgadywania.
-- Przebudowa tabeli nie jest potrzebna, bo CHECK dotyczy tylko nowej kolumny.

ALTER TABLE srodek_trwaly ADD COLUMN rodzaj_wnip TEXT
    CHECK (rodzaj_wnip IS NULL OR rodzaj_wnip IN (
        'licencja_program', 'licencja_film_emisja', 'prace_rozwojowe', 'pozostale'
    ));
