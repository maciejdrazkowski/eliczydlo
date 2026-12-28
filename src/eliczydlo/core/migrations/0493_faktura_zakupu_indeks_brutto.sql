-- Indeks po kwocie brutto faktur zakupu. Wyszukiwanie zapłat po kwocie (`bank.dopasowanie._zakupy_z_kwota`) filtruje
-- `CAST(brutto AS REAL)`, a bez indeksu każda pozycja wyciągu przeglądała całą tabelę faktur zakupu.
CREATE INDEX IF NOT EXISTS idx_faktura_zakupu_brutto ON faktura_zakupu (CAST(brutto AS REAL));
