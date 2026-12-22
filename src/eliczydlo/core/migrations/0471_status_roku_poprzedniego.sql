-- Status jednostki mikro albo małej zależy od roku poprzedniego (art. 3 ust. 1 pkt 1a i 1b ustawy o rachunkowości):
-- status trzyma się albo traci dopiero przy przekroczeniu w dwóch kolejnych latach. Gdy księgi mają wszystkie lata
-- od początku działalności, program liczy go kolejno od pierwszego roku. Gdy nie mają, program nie zna statusu roku
-- poprzedniego i nie zgaduje: człowiek podaje go dla okresu, z datą i osobą, a zmiana zostaje w dzienniku.
--
-- `okres_id` to okres, którego sprawozdanie korzysta ze statusu roku poprzedzającego. Wpis zamkniętego okresu nie
-- zmienia się w programie (odmowa w `uslugi.ksiegi`). Kolumna `entity_id` i wyzwalacz jak w migracji 0403.
CREATE TABLE status_poprzedniego_roku (
    okres_id INTEGER PRIMARY KEY REFERENCES okres_obrotowy (id),
    kategoria TEXT NOT NULL CHECK (kategoria IN ('mikro', 'mala', 'inna')),
    osoba TEXT NOT NULL CHECK (trim(osoba) <> ''),
    dzien TEXT NOT NULL CHECK (dzien GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_status_poprzedniego_roku_entity_id
AFTER INSERT ON status_poprzedniego_roku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE status_poprzedniego_roku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
