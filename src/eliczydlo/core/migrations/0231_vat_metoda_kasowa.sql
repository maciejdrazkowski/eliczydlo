-- Migracja 0231: metoda kasowa VAT po stronie sprzedaży (art. 21 ust. 1 ustawy o VAT).
--
-- `rejestr_vat_sprzedaz.kasowa` = 1 dla faktury wystawionej na metodzie kasowej. Wiersz
-- takiej faktury niesie kwoty całej faktury i okres wykonania (do limitu małego podatnika,
-- art. 2 pkt 25), a do JPK wchodzą z niego tylko części z dni zapłaty (`jpk.dane.zbierz`
-- czyta je przez `podatki.vat_kasowy`).
--
-- `nabywca_czynny` = stan nabywcy na dzień wykonania: 1 czynny podatnik VAT (art. 21 ust. 1
-- pkt 1, bez limitu 180 dni), 0 pozostali (pkt 2). Pole NULL przy fakturze bez metody kasowej.
--
-- `vat_kasowy_zaplata` to zapłaty spoza wyciągu bankowego, które program ma wliczyć do
-- obowiązku podatkowego (kwota brutto i data). Zapłaty z dopasowanego wyciągu czyta się z
-- `wyciag_pozycja`, tej tabeli nie rusza się. Część netto i VAT nie są zapisywane: liczą się
-- z kolejności zapłat przy każdym odczycie, żeby kolejna zapłata nie rozjechała zapisanych kwot.

BEGIN;

ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN kasowa INTEGER NOT NULL DEFAULT 0
    CHECK (kasowa IN (0, 1));

ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN nabywca_czynny INTEGER
    CHECK (nabywca_czynny IS NULL OR nabywca_czynny IN (0, 1));

CREATE TABLE IF NOT EXISTS vat_kasowy_zaplata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_sprzedazy_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    data_zaplaty TEXT NOT NULL CHECK (date(data_zaplaty) IS data_zaplaty),
    kwota_brutto TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_vat_kasowy_zaplata_faktura
    ON vat_kasowy_zaplata (faktura_sprzedazy_id);

CREATE TRIGGER IF NOT EXISTS trg_vat_kasowy_zaplata_entity_id
AFTER INSERT ON vat_kasowy_zaplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_kasowy_zaplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
