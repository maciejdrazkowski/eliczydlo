-- Status VAT dostawcy z wykazu podatników VAT na konkretny dzień (art. 108g ust. 3 ustawy o VAT:
-- status ustala się na dzień dokonywania płatności, według wykazu z art. 96b ust. 1). Zapis
-- `kontrahenci_cache` trzyma tylko ostatnie sprawdzenie, więc nie odpowiada na pytanie o dzień
-- płatności sprzed tego sprawdzenia. Ta tabela zapisuje każdą odpowiedź wykazu z datą zapytania.
-- Brak wiersza dla (nip, dzien) znaczy brak odpowiedzi na ten dzień, nie „niezarejestrowany".
-- Wierszy nie nadpisujemy: `request_id` jest dowodem, że zapytanie się odbyło, więc każde
-- zapytanie zostaje w historii, a odczyt bierze najnowszy wiersz.
CREATE TABLE IF NOT EXISTS status_vat_dostawcy_na_dzien (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nip TEXT NOT NULL CHECK (length(nip) > 0),
    dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
    status_vat TEXT NOT NULL CHECK (length(status_vat) > 0),
    request_id TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_status_vat_dostawcy_na_dzien_nip_dzien
    ON status_vat_dostawcy_na_dzien (nip, dzien);

CREATE TRIGGER IF NOT EXISTS trg_status_vat_dostawcy_na_dzien_entity_id
AFTER INSERT ON status_vat_dostawcy_na_dzien
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE status_vat_dostawcy_na_dzien
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
