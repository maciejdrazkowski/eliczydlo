-- Migracja 0105: zwolnienia z art. 21 ust. 1 pkt 152–154 ustawy o PIT w umowie płacowej
-- i przychód zwolniony z tych punktów w pozycji listy płac.
--
-- Płatnik stosuje zwolnienie tylko po oświadczeniu pracownika (art. 31a ust. 1 ustawy o PIT),
-- więc oświadczenie jest osobnym wierszem umowy: rodzaj, data, a dla pkt 152 rok pierwszy
-- z czterech lat, a dla pkt 153 liczba dzieci. Wiek z pkt 154 bierze program z PESEL.
-- Tabela zamiast kolumn w `umowa_placowa`: migracja 0149 przebudowuje tę tabelę, a przebudowa
-- przepisuje tylko wymienione kolumny, więc kolumny dodane wcześniej by zginęły.
--
-- Pozycja trzyma przychód z pkt 152–154 osobno od pkt 148 (`zwolniony_art21`), bo PIT-11
-- ma na nie osobne pozycje (P_109 i P_114), a limit z art. 21 ust. 44 liczy oba razem.
-- Stare pozycje nie mają zwolnienia, więc dostają zero.

BEGIN;

CREATE TABLE IF NOT EXISTS umowa_zwolnienie_art21 (
    umowa_placowa_id INTEGER PRIMARY KEY REFERENCES umowa_placowa (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('powrot_152', 'rodzina_153', 'emeryt_154')),
    data_oswiadczenia TEXT NOT NULL CHECK (date(data_oswiadczenia) IS data_oswiadczenia),
    rok_od INTEGER,
    dzieci INTEGER,
    CHECK ((rodzaj = 'powrot_152') = (rok_od IS NOT NULL)),
    CHECK ((rodzaj = 'rodzina_153') = (dzieci IS NOT NULL))
);

ALTER TABLE pozycja_listy_plac ADD COLUMN zwolniony_152_154 TEXT NOT NULL DEFAULT '0'
    CHECK (zwolniony_152_154 GLOB '[0-9]*');

COMMIT;
