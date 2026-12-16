-- Pozycja listy płac za część miesiąca: liczba dni, w których pracownik faktycznie pracował
-- w miesiącu należności. Minimalne wynagrodzenie jest wtedy proporcjonalne do dni
-- (minimalne wynagrodzenie za pełny miesiąc × dni / dni kalendarzowe miesiąca), a podstawę
-- składek i zaliczki nadal stanowi wynagrodzenie faktyczne.
--
-- NULL znaczy pełny miesiąc. Ograniczenie 1-31 chroni przed wpisem spoza kalendarza; zgodność
-- z okresem umowy sprawdza usługa, bo tu nie ma dostępu do daty umowy.

ALTER TABLE pozycja_listy_plac
    ADD COLUMN dni_przepracowane INTEGER
    CHECK (
        dni_przepracowane IS NULL
        OR dni_przepracowane BETWEEN 1 AND 31
    );
