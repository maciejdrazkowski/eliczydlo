-- Migracja 0214: korekta środka o wartości początkowej do 15 000 zł (art. 91 ust. 7b i 7c
-- ustawy o VAT). Taki środek nie ma korekty wieloletniej: korekta jest jednorazowa, w
-- deklaracji za okres zmiany, o ile zmiana nastąpiła w 12 miesiącach od końca okresu
-- rozliczeniowego oddania do użytkowania. Liczy się więc miesiąc oddania, a rodzaj
-- nieruchomości przepis pyta tylko przy wartości powyżej 15 000 zł. Dlatego
-- `nieruchomosc` może być NULL, a `miesiac_oddania` to nowa kolumna.
--
-- Przebudowa tabeli, bo SQLite nie zmienia NOT NULL ani CHECK-a przez ALTER. Istniejące
-- wiersze przechodzą bez zmian: `nieruchomosc` była wymagana, a `miesiac_oddania` jest NULL.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE rejestr_vat_srodek_korekty_nowa (
    faktura_zakupu_id INTEGER PRIMARY KEY REFERENCES faktura_zakupu (id),
    rok_oddania INTEGER CHECK (rok_oddania IS NULL OR rok_oddania BETWEEN 1900 AND 2100),
    miesiac_oddania INTEGER CHECK (miesiac_oddania IS NULL OR miesiac_oddania BETWEEN 1 AND 12),
    nieruchomosc INTEGER CHECK (nieruchomosc IS NULL OR nieruchomosc IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO rejestr_vat_srodek_korekty_nowa (
    faktura_zakupu_id, rok_oddania, nieruchomosc, utworzono_ts, entity_id
)
SELECT faktura_zakupu_id, rok_oddania, nieruchomosc, utworzono_ts, entity_id
FROM rejestr_vat_srodek_korekty;

DROP TABLE rejestr_vat_srodek_korekty;
ALTER TABLE rejestr_vat_srodek_korekty_nowa RENAME TO rejestr_vat_srodek_korekty;

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_srodek_korekty_entity_id
AFTER INSERT ON rejestr_vat_srodek_korekty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_srodek_korekty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
