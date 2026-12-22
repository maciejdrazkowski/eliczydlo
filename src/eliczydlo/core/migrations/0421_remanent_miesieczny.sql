-- Remanent na koniec miesiąca (art. 44 ust. 2 ustawy o PIT): różnica z poprzednim stanem wchodzi do
-- dochodu tego miesiąca (art. 24 ust. 2), a z niej zaliczka i podstawa składki zdrowotnej. Grudzień nie
-- ma tu wiersza: koniec roku idzie przez `remanent` (typ 'koncowy'). `miesiac`: RRRR-MM, `wartosc`: TEXT
-- jak pozostałe kwoty, zawsze >= 0 (sprawdza `kpir.remanent_miesieczny.zapisz_remanent_miesieczny`).
-- Tabela jest w osobnej migracji, bo 0321 jest już w scal-08: baza z tego pnia nie dostałaby jej inaczej.
CREATE TABLE IF NOT EXISTS remanent_miesieczny (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    miesiac TEXT NOT NULL UNIQUE CHECK (miesiac GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    wartosc TEXT NOT NULL,
    data TEXT NOT NULL,
    -- migracja 0016 — znacznik podmiotu.
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_remanent_miesieczny_entity_id
AFTER INSERT ON remanent_miesieczny
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE remanent_miesieczny
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Nadwyżka z 0321 też musi nieść znacznik podmiotu, inaczej test kompletności znaczników (test_core_podmiot)
-- pada i wiersz nie ma pochodzenia. Ten sam wzorzec co w migracji 0016.
ALTER TABLE jpk_nadwyzka_otwarcia ADD COLUMN entity_id TEXT NOT NULL DEFAULT '';

-- Wiersze sprzed tej migracji dostają znacznik jednorazowo: wyzwalacz działa tylko przy wstawieniu.
UPDATE jpk_nadwyzka_otwarcia SET entity_id = (SELECT entity_id FROM podmiot) WHERE entity_id = '' AND EXISTS (SELECT 1 FROM podmiot);

CREATE TRIGGER IF NOT EXISTS trg_jpk_nadwyzka_otwarcia_entity_id
AFTER INSERT ON jpk_nadwyzka_otwarcia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_nadwyzka_otwarcia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
