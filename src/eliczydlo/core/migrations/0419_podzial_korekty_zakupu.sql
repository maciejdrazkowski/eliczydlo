-- Podział kwoty zbiorczej korekty zakupu między faktury pierwotne (art. 86 ust. 19a
-- ustawy o VAT, metoda kasowa). Korekta, która koryguje kilka faktur jednym dokumentem,
-- nie niesie w XML kwoty przypadającej na każdą z nich, a od tego zależy, ile odliczonego
-- VAT korekta zmniejsza w danym miesiącu. Wiersz to część kwoty korekty przypisana jednej
-- fakturze pierwotnej, wpisana przez użytkownika.
--
-- Kwota idzie napisem dziesiętnym z dwoma miejscami po przecinku (konwencja kwot
-- programu: TEXT, nigdy REAL). Kwoty wierszy jednej korekty sumują się do jej kwoty
-- i to sprawdza warstwa usług (`uslugi.vat_kasowy.podziel_korekte_zakupu`), bo zależy
-- od faktur i korekty, a nie od samej tabeli. Podział jednej korekty zastępuje poprzedni.
--
-- CZEGO TU CELOWO NIE MA: sprawdzenia sumy i tego, czy faktury są pierwotnymi tej korekty.
-- To reguły usług.

CREATE TABLE IF NOT EXISTS podzial_korekty_zakupu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    korekta_faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),

    kwota_brutto TEXT NOT NULL
        CHECK (kwota_brutto GLOB '[0-9].[0-9][0-9]' OR kwota_brutto GLOB '[0-9]*[0-9].[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (korekta_faktura_zakupu_id, faktura_zakupu_id)
);

CREATE TRIGGER IF NOT EXISTS trg_podzial_korekty_zakupu_entity_id
AFTER INSERT ON podzial_korekty_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE podzial_korekty_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
