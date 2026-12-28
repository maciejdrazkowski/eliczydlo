-- Koniec obowiązku podatku lokalnego: po sprzedaży lokalu albo pojazdu program przestaje pilnować podatku od roku,
-- który zapisała właściciel firmy. Jeden wiersz na podatek; brak wiersza znaczy, że obowiązek trwa.
-- Numer podmiotu wpisuje wyzwalacz jak w sąsiednich tabelach podatków lokalnych (migracja 0187).
CREATE TABLE podatek_lokalny_koniec (
    podatek TEXT PRIMARY KEY,
    od_roku INTEGER NOT NULL CHECK (od_roku BETWEEN 2000 AND 2100),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_podatek_lokalny_koniec_entity_id
AFTER INSERT ON podatek_lokalny_koniec
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE podatek_lokalny_koniec
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
