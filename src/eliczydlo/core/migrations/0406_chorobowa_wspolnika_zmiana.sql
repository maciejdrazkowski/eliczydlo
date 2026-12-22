-- Migracja 0406: zmiana dobrowolnej chorobowej wspólnika od wybranego dnia.
--
-- Odpowiedź w `okres_wspolnika.chorobowa` (migracja 0313) obowiązuje od początku okresu i zostaje
-- bez zmian, więc istniejące wiersze nie zmieniają znaczenia. Zmiana, która już działa, zapisuje się
-- tutaj: od pierwszego dnia miesiąca `od` obowiązuje `chorobowa`, a miesiące wcześniejsze zachowują
-- odpowiedź, która była w mocy. `od` to zawsze pierwszy dzień miesiąca, bo składka liczy się za miesiąc.
-- `od` to dzień z wniosku złożonego w ZUS (art. 14 ust. 1 u.s.u.s.), więc może być przed dniem wpisu do programu.
CREATE TABLE okres_wspolnika_chorobowa (
    id INTEGER PRIMARY KEY,
    okres_wspolnika_id INTEGER NOT NULL REFERENCES okres_wspolnika (id),
    od TEXT NOT NULL CHECK (date(od) IS od AND substr(od, 9, 2) = '01'),
    chorobowa INTEGER NOT NULL CHECK (chorobowa IN (0, 1)),
    UNIQUE (okres_wspolnika_id, od)
);
