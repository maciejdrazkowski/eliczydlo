-- Migracja 0114 — wynagrodzenia w naturze ujęte w innych kolumnach księgi.
--
-- POWÓD: objaśnienie 22 pkt 2 lit. b rozporządzenia (Dz.U. 2025 poz. 1299)
-- każe przy liczeniu kosztów uzyskania pomniejszyć wydatki z kolumny 16
-- o wartość wynagrodzeń w naturze, których koszt jest już wykazany w innej
-- kolumnie (np. zakup towarów w kolumnie 12). Bez tej kwoty ten sam koszt
-- liczy się dwa razy: raz jako wynagrodzenie w kolumnie 14 (wchodzi do 16),
-- raz jako zakup w kolumnie 12.
--
-- Kwota jest częścią kolumny 14 wpisu, więc jeden wpis KPiR ma najwyżej jedną
-- taką kwotę. Wpis trzyma się wpisu księgi (nie listy płac), bo to on rozstrzyga
-- o kosztach miesiąca i o pieczęci zamkniętego roku.

BEGIN;

CREATE TABLE IF NOT EXISTS wynagrodzenie_natura (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    kpir_wpis_id INTEGER NOT NULL UNIQUE REFERENCES kpir_wpis (id),

    -- Dodatnia kwota 'NNN.NN' (ta sama postać co kolumny kwotowe kpir_wpis).
    kwota TEXT NOT NULL CHECK (
        kwota GLOB '[0-9]*.[0-9][0-9]'
        AND kwota NOT GLOB '*[^0-9.]*'
        AND kwota NOT GLOB '*.*.*'
        AND CAST(kwota AS REAL) > 0
    ),

    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_wynagrodzenie_natura_entity
    ON wynagrodzenie_natura (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_wynagrodzenie_natura_entity_id
AFTER INSERT ON wynagrodzenie_natura
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wynagrodzenie_natura
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
