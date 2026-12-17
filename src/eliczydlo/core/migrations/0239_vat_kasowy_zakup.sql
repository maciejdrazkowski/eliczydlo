-- Migracja 0239: zakup od nabywcy na metodzie kasowej (art. 86 ust. 10e ustawy o VAT).
--
-- Mały podatnik na metodzie kasowej odlicza VAT naliczony dopiero w rozliczeniu za okres, w którym
-- zapłacił za towar albo usługę. `rejestr_vat_zakup.kasowa` = 1 dla zakupu zapisanego w czasie
-- takiego okresu. Wiersz niesie kwoty całej faktury, ale JPK wykazuje z niego części z dni zapłaty
-- (`podatki.vat_kasowy.zakupy_okresu`), tak jak sprzedaż na metodzie kasowej.
--
-- `vat_kasowy_zaplata_zakup` to zapłaty za taki zakup spoza wyciągu bankowego, wpisane ręcznie.
-- Zapłaty z dopasowanego wyciągu (`wyciag_pozycja`) i gotówkowe (`zaplata_bez_rachunku`) czyta się
-- z ich tabel, tej tabeli nie dublują. Kwota dodatnia, data dnia zapłaty.

BEGIN;

ALTER TABLE rejestr_vat_zakup ADD COLUMN kasowa INTEGER NOT NULL DEFAULT 0
    CHECK (kasowa IN (0, 1));

CREATE TABLE IF NOT EXISTS vat_kasowy_zaplata_zakup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    data_zaplaty TEXT NOT NULL CHECK (date(data_zaplaty) IS data_zaplaty),
    kwota_brutto TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_vat_kasowy_zaplata_zakup_faktura
    ON vat_kasowy_zaplata_zakup (faktura_zakupu_id);

CREATE TRIGGER IF NOT EXISTS trg_vat_kasowy_zaplata_zakup_entity_id
AFTER INSERT ON vat_kasowy_zaplata_zakup
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_kasowy_zaplata_zakup
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
