-- Migracja 0197: otwarcie likwidacji spółki (KSH art. 274, 277; UoR art. 12 ust. 2 pkt 6).
--
-- POWÓD. Otwarcie likwidacji dzieli rok obrotowy: księgi zamyka się na dzień przed
-- otwarciem, a od dnia otwarcia prowadzi się księgi likwidacyjne. Podział jest zdarzeniem
-- prawnym, którego data i podstawa (uchwała albo wpis) muszą zostać w bazie, bo od nich
-- liczą się terminy CIT-8, zgłoszenia do KRS i sprawozdania. Sam okres obrotowy tego nie
-- niesie: jest tylko para dat, bez informacji, że zaczął się likwidacją.
--
-- Jedna likwidacja na podmiot: spółka otwiera likwidację raz, a wykreślenie z KRS kończy
-- podmiot. Drugi wiersz to odmowa, nie kolejny wpis.

CREATE TABLE IF NOT EXISTS likwidacja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- `date(x) IS x`: napis, który nie jest datą, dawałby NULL zamiast odmowy.
    data_otwarcia TEXT NOT NULL CHECK (date(data_otwarcia) IS data_otwarcia),

    -- Skąd wiadomo o otwarciu: numer uchwały albo wpis do KRS. Bez źródła wpis
    -- byłby czyjąś pamięcią, nie ustaleniem (jak `podstawa` w `okres_zawieszenia`).
    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    -- Okres, który kończy się dniem przed otwarciem (po skróceniu, zamknięty).
    okres_przed_id INTEGER NOT NULL REFERENCES okres_obrotowy (id),

    -- Pierwszy okres likwidacji. Jeden okres należy do najwyżej jednej likwidacji.
    okres_id INTEGER NOT NULL UNIQUE REFERENCES okres_obrotowy (id),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_likwidacja_jedna
BEFORE INSERT ON likwidacja
WHEN EXISTS (SELECT 1 FROM likwidacja)
BEGIN
    SELECT RAISE(ABORT,
        'Spółka ma już otwartą likwidację. Druga likwidacja w tym samym podmiocie nie ma podstawy: wykreślenie z KRS kończy podmiot.');
END;

-- Otwarcie jest zdarzeniem z datą i podstawą. Zmiana albo usunięcie wiersza
-- zostawiłaby księgi i terminy liczone z dwóch różnych dat.
CREATE TRIGGER IF NOT EXISTS trg_likwidacja_bez_zmian
BEFORE UPDATE ON likwidacja
BEGIN
    SELECT RAISE(ABORT,
        'Otwarcie likwidacji nie zmienia się po zapisie. Zmiana daty to nowe zdarzenie, nie edycja wiersza.');
END;

CREATE TRIGGER IF NOT EXISTS trg_likwidacja_bez_usuwania
BEFORE DELETE ON likwidacja
BEGIN
    SELECT RAISE(ABORT,
        'Otwarcia likwidacji nie usuwa się z bazy: to podstawa terminów i granic okresów po nim.');
END;

CREATE TRIGGER IF NOT EXISTS trg_likwidacja_entity_id
AFTER INSERT ON likwidacja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE likwidacja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
