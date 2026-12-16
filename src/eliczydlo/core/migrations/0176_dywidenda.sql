-- Dywidenda i zaliczka na dywidendę wypłacane wspólnikowi (KSH art. 191-195).
-- Wpis zapisuje uchwałę, dzień dywidendy i datę wypłaty razem z obliczonym
-- podatkiem (PIT art. 30a ust. 1 pkt 4, art. 41 ust. 4). Kwoty w groszach, daty
-- ISO RRRR-MM-DD. Podatek zapisany przy wpisie: zmiana stawki później nie
-- przepisuje wypłaty, która już się odbyła.

BEGIN;

CREATE TABLE IF NOT EXISTS dywidenda (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('dywidenda', 'zaliczka')),
    rok_obrotowy INTEGER NOT NULL CHECK (rok_obrotowy BETWEEN 2000 AND 2100),
    wspolnik TEXT NOT NULL CHECK (length(trim(wspolnik)) > 0),

    uchwala_data TEXT NOT NULL
        CHECK (uchwala_data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Dzień dywidendy dotyczy tylko dywidendy (art. 193 § 3); przy zaliczce brak.
    dzien_dywidendy TEXT
        CHECK (dzien_dywidendy IS NULL
               OR dzien_dywidendy GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Podstawa zaliczki (art. 195 § 1) tylko przy zaliczce.
    podstawa_zaliczki_grosze INTEGER
        CHECK (podstawa_zaliczki_grosze IS NULL OR podstawa_zaliczki_grosze >= 0),

    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    data_wyplaty TEXT NOT NULL
        CHECK (data_wyplaty GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    pit_grosze INTEGER NOT NULL CHECK (pit_grosze >= 0),
    termin_wplaty TEXT NOT NULL
        CHECK (termin_wplaty GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_dywidenda_entity_id
AFTER INSERT ON dywidenda
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dywidenda
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
