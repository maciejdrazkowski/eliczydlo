-- Potwierdzenie przez człowieka, że płatnik był zgłoszony w ZUS nieprzerwanie od 1 stycznia do
-- 31 grudnia roku, za który przekazuje informację ZUS-IWA, i przez co najmniej 1 dzień w styczniu
-- następnego roku (art. 31 ust. 7 ustawy o ubezpieczeniach wypadkowych). Program tego nie sprawdzi
-- sam, bo zgłoszenia w ZUS leżą poza programem.
--
-- Wiersz za rok to potwierdzenie. Brak wiersza nie blokuje terminu: termin ZUS-IWA zostaje
-- w skrzynce z zaleceniem „sprawdź”.

CREATE TABLE iwa_ciaglosc_zgloszenia (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 2000 AND 2999),
    zapisano TEXT NOT NULL DEFAULT (date('now'))
        CHECK (zapisano GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);
