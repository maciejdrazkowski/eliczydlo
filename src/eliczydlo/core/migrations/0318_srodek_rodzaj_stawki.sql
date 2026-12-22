-- Rodzaj stawki składnika przy przyjęciu (art. 22i ust. 5 i 9 PIT, art. 16i ust. 5 i 9 CIT).
--
-- `obnizona`: stawka niższa od stawki z Wykazu, którą podatnik przyjął ustawowo (ust. 5).
-- Taka stawka może być później zmieniona na rok (ust. 9), a granice podwyższenia liczą się
-- od stawki z Wykazu, nie od obniżonej. `indywidualna`: stawka art. 22j, której zmiana na rok
-- nie jest objęta przepisem. NULL: stawka z Wykazu albo składnik sprzed tej migracji; dla
-- niego program ocenia stawkę po wartości, tak jak dotąd.
ALTER TABLE srodek_trwaly ADD COLUMN rodzaj_stawki TEXT
    CHECK (rodzaj_stawki IN ('obnizona', 'indywidualna'));
