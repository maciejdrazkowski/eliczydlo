-- Potwierdzenie, że składnik KŚT 110 należy do placówki opiekuńczo-wychowawczej albo domu opieki
-- społecznej bez opieki medycznej (Wykaz, 2,5 %). Sam symbol tego nie mówi, więc odpis dla KST 110
-- program liczy tylko przy tym potwierdzeniu, a zapisanym w wierszu, nie tylko w pamięci okna.
--
-- 1: potwierdzenie złożone przy przyjęciu albo poleceniem `srodki-trwale uzupelnij --potwierdzam-placowke`.
-- NULL: brak potwierdzenia. Dotyczy to wierszy sprzed tej migracji i składników innych symboli.
-- Wartości dla istniejących wierszy NIE wpisujemy: program nie wie, czy podatnik takie potwierdzenie
-- złożył, więc stary wiersz 110 dostaje odmowę odpisu, dopóki podatnik go nie potwierdzi.
ALTER TABLE srodek_trwaly ADD COLUMN potwierdzenie_placowki INTEGER
    CHECK (potwierdzenie_placowki IS NULL OR potwierdzenie_placowki = 1);
