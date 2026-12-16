-- Okres wspólnika jedynego wspólnika spółki z o.o. (SUS art. 8 ust. 6 pkt 4, art. 13 pkt 4a):
-- od dnia wpisu spółki do KRS do dnia wykreślenia. Osoba jest ta sama co w kartotece
-- ubezpieczonych (`ubezpieczony`), ale okres idzie do osobnej tabeli, a nie do
-- `okres_ubezpieczenia`: to drugi tytuł ubezpieczenia, który trwa równolegle z działalnością
-- (JDG), a tamta tabela nie pozwala na dwa nakładające się okresy tej samej osoby.
--
-- Kodu tytułu nie ma w wierszu: tytuł wspólnika jest jeden (05 43 00, wykaz DU/2026/518
-- załącznik nr 24 pkt I), więc kolumna powtarzałaby stałą.
--
-- Zasady jak dla `okres_ubezpieczenia`: NULL w `obowiazuje_do` znaczy „podlega nadal”, najwyżej
-- jeden otwarty okres na osobę, okresy tej samej osoby nie nachodzą na siebie.

CREATE TABLE IF NOT EXISTS okres_wspolnika (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_okres_wspolnika_osoba
    ON okres_wspolnika (ubezpieczony_id, obowiazuje_od);

CREATE UNIQUE INDEX IF NOT EXISTS uq_okres_wspolnika_otwarty
    ON okres_wspolnika (ubezpieczony_id)
    WHERE obowiazuje_do IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_okres_wspolnika_nakladanie_insert
BEFORE INSERT ON okres_wspolnika
WHEN EXISTS (
    SELECT 1 FROM okres_wspolnika AS o
     WHERE o.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.obowiazuje_od <= COALESCE(o.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= o.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okres wspólnika nachodzi na inny okres wspólnika tej osoby. Domknij poprzedni okres datą wykreślenia.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_wspolnika_nakladanie_update
BEFORE UPDATE OF ubezpieczony_id, obowiazuje_od, obowiazuje_do ON okres_wspolnika
WHEN EXISTS (
    SELECT 1 FROM okres_wspolnika AS o
     WHERE o.id <> NEW.id
       AND o.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.obowiazuje_od <= COALESCE(o.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= o.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony okres wspólnika nachodzi na inny okres wspólnika tej osoby. Domknij sąsiedni okres, zanim rozszerzysz ten.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_wspolnika_entity_id
AFTER INSERT ON okres_wspolnika
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE okres_wspolnika
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
