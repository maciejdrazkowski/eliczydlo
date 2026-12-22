-- Gałąź W60, runda 4 (uwagi C074#7, C074#8, C225#4).
--
-- Tytuł składek wspólnika obowiązuje od miesiąca, nie od całego okresu. Zmiana tytułu w połowie
-- okresu nie może działać wstecz na minione miesiące, a okresu nie da się podzielić: daty to wpis
-- i wykreślenie z KRS. Każdy wiersz to zmiana od `od_miesiaca` (pierwszy dzień miesiąca). Tytuł
-- miesiąca to ostatnia zmiana nie późniejsza niż ten miesiąc.
CREATE TABLE IF NOT EXISTS wspolnik_tytul_skladek (
    id INTEGER PRIMARY KEY,
    okres_id INTEGER NOT NULL REFERENCES okres_wspolnika (id),
    od_miesiaca TEXT NOT NULL CHECK (od_miesiaca GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-01'),
    tytul_skladek TEXT NOT NULL CHECK (tytul_skladek IN ('jdg', 'wspolnik')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (okres_id, od_miesiaca)
);

-- Istniejący tytuł przechodzi na miesiąc początku okresu, czyli na tę samą regułę, którą miał przed zmianą.
INSERT INTO wspolnik_tytul_skladek (okres_id, od_miesiaca, tytul_skladek)
SELECT id, substr(obowiazuje_od, 1, 7) || '-01', tytul_skladek
  FROM okres_wspolnika
 WHERE tytul_skladek IS NOT NULL;

ALTER TABLE okres_wspolnika DROP COLUMN tytul_skladek;

CREATE TRIGGER IF NOT EXISTS trg_wspolnik_tytul_skladek_entity_id
AFTER INSERT ON wspolnik_tytul_skladek
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wspolnik_tytul_skladek
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zgłoszenie ZUA albo ZWUA przygotowane przez program dla okresu wspólnika. Po nim okres nie
-- da się poprawić ani usunąć (program nie wie, czy plik poszedł do ZUS, więc odmawia od przygotowania).
CREATE TABLE IF NOT EXISTS wspolnik_zgloszenie (
    id INTEGER PRIMARY KEY,
    okres_id INTEGER NOT NULL REFERENCES okres_wspolnika (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ZUA', 'ZWUA')),
    sciezka TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_wspolnik_zgloszenie_entity_id
AFTER INSERT ON wspolnik_zgloszenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wspolnik_zgloszenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wynagrodzenie płatnika bez ujęcia w księgach (przyczyna_braku) można oznaczyć jako ujęte ręcznie.
-- Znacznik to czas oznaczenia; NULL znaczy, że pozycja nadal czeka w Skrzynce.
ALTER TABLE wynagrodzenie_platnika_dra ADD COLUMN ujete_recznie_ts TEXT;
