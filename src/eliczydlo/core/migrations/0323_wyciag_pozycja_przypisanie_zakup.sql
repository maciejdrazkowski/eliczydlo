-- Podział zapłaty za zakup (C001#9): jeden wydatek z wyciągu rozdzielony na kilka faktur zakupu, każda z własną
-- kwotą. Kwoty w groszach (liczba całkowita), bo pozycja trzyma Decimal jako TEXT. Równość sumy z kwotą wydatku
-- pilnuje usługa `bank.dopasowanie.rozdziel_zaplate_zakupu`; trigger pilnuje tylko tego, czego baza może pilnować:
-- suma przydziałów nie przekracza kwoty pozycji. Tabela jest osobna od `wyciag_pozycja_przypisanie` (sprzedaż),
-- żeby dwie gałęzie nie kolidowały w migracjach i w nazwach.
CREATE TABLE IF NOT EXISTS wyciag_pozycja_przypisanie_zakup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    -- Czy ta faktura zapłacona w mechanizmie podzielonej płatności (art. 108a ust. 1a ustawy o VAT), jak w 0232.
    -- NULL znaczy „nie rozstrzygnięto”: dla każdego przydziału osobno, bo jedna zapłata może płacić różne faktury.
    zaplata_mpp INTEGER CHECK (zaplata_mpp IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (pozycja_id, faktura_zakupu_id)
);

CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_przypisanie_zakup_faktura
    ON wyciag_pozycja_przypisanie_zakup (faktura_zakupu_id);

CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_przypisanie_zakup_suma
BEFORE INSERT ON wyciag_pozycja_przypisanie_zakup
WHEN (SELECT COALESCE(SUM(kwota_grosze), 0) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = NEW.pozycja_id)
   + NEW.kwota_grosze
   > (SELECT CAST(ROUND(ABS(CAST(kwota AS REAL)) * 100) AS INTEGER) FROM wyciag_pozycja WHERE id = NEW.pozycja_id)
BEGIN
    SELECT RAISE(ABORT, 'Przydziały zapłaty przekraczają jej kwotę na wyciągu.');
END;

-- Znacznik podmiotu jak w 0157: każda tabela biznesowa ma go nieść (test_core_podmiot). Tabela jest nowa,
-- więc nie ma wierszy do uzupełnienia wstecznie; wyzwalacz wypełnia znacznik dla każdego nowego przydziału.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_przypisanie_zakup_entity_id
AFTER INSERT ON wyciag_pozycja_przypisanie_zakup
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja_przypisanie_zakup
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
