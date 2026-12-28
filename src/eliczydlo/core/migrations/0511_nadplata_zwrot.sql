-- Zwrot nadpłaty VAT odnotowany przez człowieka: urząd zwrócił pieniądze (sposob `zwrot`) albo zaliczył je
-- na inne zobowiązanie (sposob `zaliczenie`). Program nie wykonuje zwrotu, więc sam tego nie wie: wpis to
-- potwierdzenie, które zdejmuje kwotę z pozycji nadpłaty (art. 77 § 1 OP). Wpłat i deklaracji nie rusza.

CREATE TABLE IF NOT EXISTS nadplata_zwrot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Rodzaj deklaracji, z której wzięła się nadpłata: JPK_V7M (miesięczne) albo JPK_V7K (kwartalne).
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('JPK_V7M', 'JPK_V7K')),
    -- Okres deklaracji w formacie RRRR-MM.
    okres TEXT NOT NULL CHECK (okres GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    -- Dzień zwrotu albo zaliczenia według urzędu.
    data TEXT NOT NULL CHECK (data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Kwota w groszach, dodatnia: zero i kwoty ujemne nie są zwrotem.
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    sposob TEXT NOT NULL CHECK (sposob IN ('zwrot', 'zaliczenie')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_nadplata_zwrot_rodzaj_okres ON nadplata_zwrot (rodzaj, okres);

CREATE TRIGGER IF NOT EXISTS trg_nadplata_zwrot_entity_id
AFTER INSERT ON nadplata_zwrot
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE nadplata_zwrot
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
