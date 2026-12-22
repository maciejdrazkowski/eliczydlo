-- Wyrównanie do 100 % za urlop macierzyński (art. 31 ust. 4) jest kwotą zasiłku, którego dotyczy: idzie na listę
-- płac za miesiąc, w którym wniosek został zapisany. Kolumna `wyrownanie_macierzynskiego` (migracja 0267) trzyma
-- kwotę na wierszu 311 z pierwszego roku życia dziecka; ta kolumna trzyma miesiąc należności listy, na którą ta
-- kwota wchodzi. NULL oznacza brak wyrównania. Wpisy sprzed tej migracji mają NULL, bo wyrównania nie liczyły.
ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN wyrownanie_miesiac_naleznosci TEXT
    CHECK (
        wyrownanie_miesiac_naleznosci IS NULL
        OR wyrownanie_miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
    );

-- Wniosek o wyrównanie złożony w miesiącu, w którym nie ma nowego zasiłku 311. Jeden wniosek na umowę i poród,
-- bo wyrównuje wszystkie zasiłki 311 pierwszego roku naraz. `zasilek_id` to wpis 311, z którym wniosek zapisano
-- (wniosek złożony przy zasiłku); NULL, gdy złożono bez wpisu. Usunięcie tego wpisu cofa wniosek.
CREATE TABLE wniosek_wyrownania_macierzynskiego (
    id INTEGER PRIMARY KEY,
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa(id),
    data_porodu TEXT NOT NULL CHECK (data_porodu GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    miesiac_naleznosci TEXT NOT NULL CHECK (miesiac_naleznosci GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    zasilek_id INTEGER REFERENCES nieobecnosc_zus_rsa(id),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (umowa_placowa_id, data_porodu)
);

CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_entity_id
AFTER INSERT ON wniosek_wyrownania_macierzynskiego
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wniosek_wyrownania_macierzynskiego
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
