-- Migracja 0104: wymiar etatu w umowie o pracę (ułamek „licznik/mianownik”, np. 1/1, 1/2).
-- Wymiar decyduje o minimum z art. 45 ust. 1 ustawy zasiłkowej (t.j. Dz.U. 2026 poz. 854), które dotyczy
-- wyłącznie pracy w pełnym wymiarze czasu pracy, i idzie do III.B p3 w DRA.
-- Stare wiersze zostają z NULL: program nie zgaduje pełnego etatu. Brak wymiaru przy umowie o pracę to
-- odmowa zasiłku i DRA z komunikatem „uzupełnij wymiar”. Wymagalność wpisu pilnuje `uslugi.place`
-- (CHECK nie może wymagać wartości od wierszy sprzed migracji).

BEGIN;

ALTER TABLE umowa_placowa ADD COLUMN wymiar_etatu TEXT
    CHECK (wymiar_etatu IS NULL
           OR (rodzaj = 'umowa_o_prace' AND wymiar_etatu GLOB '[1-9]*/[1-9]*'));

COMMIT;
