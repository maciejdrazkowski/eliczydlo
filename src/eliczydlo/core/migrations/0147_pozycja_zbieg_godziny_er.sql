-- Pozycja listy płac: podstawa emerytalna i rentowa po limicie rocznym, podstawa
-- z etatu u innego płatnika i liczba godzin zlecenia.
--
-- `podstawa_er` to podstawa E i R wpisana do narastania roku: przy przekroczeniu
-- 30-krotności (art. 19 ust. 1 u.s.u.s.) składki emerytalne i rentowe liczą się
-- tylko od części podstawy mieszczącej się w limicie, a chorobowe, wypadkowe i
-- FGŚP od całej. Stare pozycje nigdy nie były ucinane (program odmawiał), więc
-- ich podstawa E/R jest równa dotychczasowej `podstawa_spoeczna`.
--
-- `podstawa_etatu` to kwota za miesiąc z etatu u innego płatnika, którą program
-- porównuje z minimalnym wynagrodzeniem (art. 9 ust. 1a u.s.u.s.) przy zbiegu
-- z umową zlecenia. `godziny` to liczba godzin zlecenia za miesiąc, z której
-- wynika stawka godzinowa (art. 8a ust. 1 ustawy o minimalnym wynagrodzeniu).
-- NULL znaczy „nie dotyczy” albo „nie wpisano” (decyduje rodzaj umowy).

ALTER TABLE pozycja_listy_plac
    ADD COLUMN podstawa_er TEXT NOT NULL DEFAULT '0';

UPDATE pozycja_listy_plac SET podstawa_er = podstawa_spoeczna;

ALTER TABLE pozycja_listy_plac
    ADD COLUMN podstawa_etatu TEXT
    CHECK (
        podstawa_etatu IS NULL
        OR podstawa_etatu GLOB '[0-9]*[0-9].[0-9][0-9]'
    );

ALTER TABLE pozycja_listy_plac
    ADD COLUMN godziny TEXT
    CHECK (
        godziny IS NULL
        OR godziny GLOB '[0-9]*[0-9].[0-9][0-9]'
    );
