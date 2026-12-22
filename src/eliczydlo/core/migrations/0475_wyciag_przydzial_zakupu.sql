-- Migracja 0475: przydział wypłaty z wyciągu na kilka faktur zakupu (`bank rozdziel` dla pozycji ujemnej).
--
-- Osobna tabela, a nie nowa kolumna w `wyciag_pozycja_przypisanie`: tamta ma NOT NULL na `faktura_sprzedazy_id`,
-- a jej odczyty należności (rozrachunki, VAT kasowy, księgi) liczą każdy wiersz jako wpłatę od klienta. Wiersz
-- zakupu wpadłby tam jako wpłata od klienta, więc zakup trzyma się osobno. Znak kwoty pozycji wyznacza kierunek,
-- więc jedna pozycja ma przydziały tylko jednej z tych tabel.

CREATE TABLE IF NOT EXISTS wyciag_pozycja_przydzial_zakupu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
    faktura_zakupu_id INTEGER NOT NULL REFERENCES faktura_zakupu (id),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (pozycja_id, faktura_zakupu_id)
);

CREATE INDEX IF NOT EXISTS idx_wyciag_pozycja_przydzial_zakupu_faktura
    ON wyciag_pozycja_przydzial_zakupu (faktura_zakupu_id);

-- Znacznik podmiotu jak w `wyciag_pozycja_przypisanie`: wiersz zapisany bez `entity_id` dostaje go od podmiotu.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_przydzial_zakupu_entity_id
AFTER INSERT ON wyciag_pozycja_przydzial_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyciag_pozycja_przydzial_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Suma przydziałów nie przekracza kwoty wypłaty (wartość bezwzględna, bo wypłata jest ujemna). Równość sumy
-- z kwotą pozycji pilnuje `bank.dopasowanie.rozdziel_wplate`.
CREATE TRIGGER IF NOT EXISTS trg_wyciag_pozycja_przydzial_zakupu_suma
BEFORE INSERT ON wyciag_pozycja_przydzial_zakupu
WHEN (SELECT COALESCE(SUM(kwota_grosze), 0) FROM wyciag_pozycja_przydzial_zakupu WHERE pozycja_id = NEW.pozycja_id)
   + NEW.kwota_grosze
   > (SELECT CAST(ROUND(ABS(CAST(kwota AS REAL)) * 100) AS INTEGER) FROM wyciag_pozycja WHERE id = NEW.pozycja_id)
BEGIN
    SELECT RAISE(ABORT, 'Przydziały wypłaty przekraczają jej kwotę na wyciągu.');
END;
