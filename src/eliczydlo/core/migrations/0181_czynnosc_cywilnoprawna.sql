-- Migracja 0181: czynności cywilnoprawne JDG wpisywane przez człowieka (PCC z czynności):
-- zakup rzeczy ruchomych od osoby prywatnej i pożyczka zaciągnięta. Pożyczka udzielona
-- też się zapisuje, bo nie ma podatku po stronie JDG, a wpis pokazuje, że czynność była.
-- Podatek i termin liczy `podatki.pcc` przy odczycie, z reguł na dzień czynności. Wpis
-- przechodzi przez `czynnosci_cywilnoprawne.zapisz` i trafia do dziennika zdarzeń.

BEGIN;

CREATE TABLE IF NOT EXISTS czynnosc_cywilnoprawna (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zakup_od_osoby_prywatnej', 'pozyczka_zaciagnieta', 'pozyczka_udzielona')),
    data TEXT NOT NULL CHECK (data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    wartosc_grosze INTEGER NOT NULL CHECK (wartosc_grosze > 0),
    -- Kto pożycza: tylko przy pożyczce zaciągniętej, i tylko „inny” (art. 9 pkt 10 lit. d).
    -- Pożyczka od osoby z I grupy nie trafia tutaj, bo jej zwolnienie liczy się inaczej.
    pozyczkodawca TEXT CHECK (pozyczkodawca IS NULL OR pozyczkodawca = 'inny'),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((rodzaj = 'pozyczka_zaciagnieta') = (pozyczkodawca IS NOT NULL))
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_czynnosc_cywilnoprawna_entity_id
AFTER INSERT ON czynnosc_cywilnoprawna
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE czynnosc_cywilnoprawna
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
