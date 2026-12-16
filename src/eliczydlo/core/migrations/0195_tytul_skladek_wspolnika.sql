-- Tytuł składek właściciela w okresie wspólnika, gdy JDG i wspólnictwo biegną równolegle.
-- Osoba prowadząca kilka rodzajów działalności pozarolniczej podlega z jednego wybranego przez siebie
-- tytułu (art. 9 ust. 3 u.s.u.s.): 'jdg' = składki z działalności, 'wspolnik' = składki wspólnika
-- liczone od najniższej podstawy pełnego ZUS z kodem 05 43 00.
--
-- NULL znaczy, że nie wybrano. Wtedy zbieg z okresem JDG w miesiącu blokuje DRA i składki miesiąca
-- (`podatki.wspolnik_tytul_nieustalony`). Okres wspólnika bez JDG w tym miesiącu nie wymaga wyboru.
-- Istniejące wiersze dostają NULL i nic w nich się nie zmienia.
ALTER TABLE okres_wspolnika ADD COLUMN tytul_skladek TEXT
    CHECK (tytul_skladek IS NULL OR tytul_skladek IN ('jdg', 'wspolnik'));
