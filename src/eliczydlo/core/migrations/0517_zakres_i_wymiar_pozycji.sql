-- Migracja 0517: zakres składek i wymiar etatu zapisane przy pozycji listy płac.
--
-- DRA i RCA czytały zakres składek, wymiar etatu i dobrowolne chorobowe z bieżącej karty umowy. Korekta karty po
-- naliczeniu listy zmieniała więc pliki, a kwoty z listy zostawały. Pozycja niesie teraz te dane z chwili liczenia,
-- tak jak kwoty. Zakres to nazwy składek oddzielone przecinkami (pusty tekst to brak składek).
-- NULL: wartości nie zapisano przy liczeniu, więc DRA bierze ją z karty, jak dotąd.
-- Pozycje sprzed tej migracji dostają wartości z kart, czyli dzisiejsze zachowanie.

BEGIN;

ALTER TABLE pozycja_listy_plac ADD COLUMN zakres TEXT;
ALTER TABLE pozycja_listy_plac ADD COLUMN wymiar_etatu TEXT;

UPDATE pozycja_listy_plac SET
    zakres = COALESCE((
        SELECT group_concat(skladka, ',')
        FROM (
            SELECT z.skladka
            FROM zakres_skladek_umowy AS z
            WHERE z.umowa_placowa_id = pozycja_listy_plac.umowa_placowa_id
            ORDER BY z.skladka
        )
    ), ''),
    wymiar_etatu = (
        SELECT u.wymiar_etatu
        FROM umowa_placowa AS u
        WHERE u.id = pozycja_listy_plac.umowa_placowa_id
    );

COMMIT;
