-- Podstawa wymiaru składek emerytalnej i rentowej z etatu (stosunek pracy)
-- za okres ubezpieczenia, w którym ten sam właściciel ma też działalność.
-- Warunek zbiegu tytułów z art. 9 ust. 1a ustawy o systemie ubezpieczeń
-- społecznych porównuje tę kwotę z minimalnym wynagrodzeniem za miesiąc:
-- niższa podstawa z etatu oznacza, że działalność też podlega ubezpieczeniom
-- emerytalnemu i rentowym, więc sam zbieg (tylko zdrowotna) nie wystarcza.
-- Kwota ma ten sam zapis co `podstawa_deklarowana` (migracja 0056): TEXT
-- z dwoma miejscami po przecinku, nigdy REAL. NULL znaczy „nie zapisano”;
-- program odmawia za zbieg w miesiącu otwartym bez tej podstawy.

ALTER TABLE okres_ubezpieczenia
    ADD COLUMN podstawa_er_z_etatu TEXT
    CHECK (
        podstawa_er_z_etatu IS NULL
        OR podstawa_er_z_etatu GLOB '[0-9]*[0-9].[0-9][0-9]'
    );
