-- Kurs EBC walut innych niż PLN i EUR do limitu obrotu UE SME (art. 113a ust. 8 w zw. z art. 113b
-- ust. 21 ustawy o VAT): jeden na walutę i rok, z pierwszego dnia roku albo z dnia, w którym EBC
-- go opublikował, gdy pierwszego nie było. Kurs euro (EUR/PLN) siedzi w `kurs_euro_sme` (0235).
-- Program nie ma źródła EBC, więc kurs wpisuje człowiek, z opisem źródła w `zrodlo`.
-- `kurs` to jednostki waluty za 1 euro, tak jak publikuje EBC: euro = netto / kurs.
CREATE TABLE IF NOT EXISTS kurs_ebc_waluty (
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2999),
    waluta TEXT NOT NULL CHECK (length(waluta) = 3 AND waluta = upper(waluta) AND waluta NOT IN ('PLN', 'EUR')),
    kurs TEXT NOT NULL CHECK (kurs GLOB '[0-9]*' AND CAST(kurs AS REAL) > 0),
    dzien_kursu TEXT NOT NULL CHECK (date(dzien_kursu) IS dzien_kursu),
    zrodlo TEXT NOT NULL CHECK (trim(zrodlo) <> ''),
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (rok, waluta)
);

CREATE TRIGGER IF NOT EXISTS trg_kurs_ebc_waluty_entity_id
AFTER INSERT ON kurs_ebc_waluty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kurs_ebc_waluty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
