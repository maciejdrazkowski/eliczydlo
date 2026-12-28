-- Koniec obowiązku podatku lokalnego: po sprzedaży lokalu albo pojazdu program przestaje pilnować podatku od roku,
-- który zapisała właściciel firmy. Jeden wiersz na podatek; brak wiersza znaczy, że obowiązek trwa.
CREATE TABLE podatek_lokalny_koniec (
    podatek TEXT PRIMARY KEY,
    od_roku INTEGER NOT NULL CHECK (od_roku BETWEEN 2000 AND 2100)
);
