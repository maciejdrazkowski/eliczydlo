-- Migracja 0329: klucz wiersza rejestru historii to numer, nabywca i data wystawienia.
--
-- Numeracja faktur wystawianych przez innych firm zaczyna się co roku od nowa, często bez roku
-- w numerze (np. "1/03" w marcu 2024 i w marcu 2025 dla tego samego stałego odbiorcy). Migracja
-- 0055 i 0278 trzymały UNIQUE (numer, nabywca_nip), więc druga z tych faktur nie dawała się
-- zapisać, a podgląd pomijał ją jako duplikat.
--
-- Wiersz jest jednoznaczny przez (numer, nabywca, data wystawienia). Duplikat (ten sam plik) pilnuje
-- usługa po skrócie sha256, a baza odtąd pilnuje tylko tej trójki. Wiersze istniejące spełniają
-- nowy warunek, bo stary UNIQUE (numer, nabywca_nip) już wykluczał pary o tym samym numerze i NIP-ie.
--
-- SQLite nie zmienia UNIQUE przez ALTER, więc tabela jest odtworzona jawnie (wzór 0278), z zachowaniem
-- id, danych, indeksu rok i wyzwalacza entity_id.

BEGIN;

CREATE TABLE faktura_import_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL,
    nabywca_nip TEXT,
    nabywca_identyfikator TEXT,
    rok INTEGER NOT NULL,
    data_wystawienia TEXT NOT NULL,
    data_sprzedazy TEXT,
    sprzedawca_nip TEXT NOT NULL,
    nabywca_nazwa TEXT NOT NULL,
    nabywca_adres TEXT,
    netto TEXT NOT NULL,
    vat TEXT NOT NULL,
    brutto TEXT NOT NULL,
    waluta TEXT NOT NULL DEFAULT 'PLN',
    termin_platnosci TEXT,
    sciezka_xml TEXT NOT NULL,
    plik_sha256 TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (numer, nabywca_nip, data_wystawienia),
    CHECK (nabywca_nip IS NOT NULL OR nabywca_identyfikator IS NOT NULL)
);

INSERT INTO faktura_import_nowa (
    id, numer, nabywca_nip, nabywca_identyfikator, rok, data_wystawienia, data_sprzedazy,
    sprzedawca_nip, nabywca_nazwa, nabywca_adres, netto, vat, brutto, waluta,
    termin_platnosci, sciezka_xml, plik_sha256, utworzono_ts, entity_id
)
SELECT
    id, numer, nabywca_nip, nabywca_identyfikator, rok, data_wystawienia, data_sprzedazy,
    sprzedawca_nip, nabywca_nazwa, nabywca_adres, netto, vat, brutto, waluta,
    termin_platnosci, sciezka_xml, plik_sha256, utworzono_ts, entity_id
FROM faktura_import;

DROP TABLE faktura_import;
ALTER TABLE faktura_import_nowa RENAME TO faktura_import;

CREATE INDEX idx_faktura_import_rok ON faktura_import (rok);

CREATE UNIQUE INDEX ux_faktura_import_bez_nip
    ON faktura_import (numer, nabywca_identyfikator, nabywca_nazwa, data_wystawienia)
    WHERE nabywca_nip IS NULL;

CREATE TRIGGER trg_faktura_import_entity_id
AFTER INSERT ON faktura_import
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_import
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
