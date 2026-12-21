-- Migracja 0287: `wplata.okres_obrotowy_id` — okres obrotowy, którego dotyczy wpłata zaliczki CIT.
--
-- Wpłata ma tylko miesiąc (RRRR-MM). Gdy miesiąc dzieli granicę dwóch okresów obrotowych, zaliczka
-- za ten miesiąc należy do jednego z nich, a z samego miesiąca tego nie widać. Kolumna niesie
-- wskazanie właściciela. NULL znaczy, że okres ustala program z miesiąca (miesiąc leży w jednym
-- okresie). Kolumna dotyczy tylko zaliczki CIT, więc tabela `wplata` nie jest przebudowywana:
-- ADD COLUMN z NULL domyślnym nie zmienia istniejących wierszy.

ALTER TABLE wplata ADD COLUMN okres_obrotowy_id INTEGER
    REFERENCES okres_obrotowy (id)
    CHECK (okres_obrotowy_id IS NULL OR rodzaj = 'zaliczka_cit');
