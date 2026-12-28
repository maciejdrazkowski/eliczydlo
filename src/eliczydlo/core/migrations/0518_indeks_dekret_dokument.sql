-- Migracja 0518: indeks dekretów po dokumencie.
--
-- Zapytania „czy dokument ma dekret” (lista faktur bez dekretu w księgach, Skrzynka) robią NOT EXISTS po
-- `dekret.dokument_id`. Bez indeksu każda sprzedaż przeglądała całą tabelę dekretów. Tabela nie zmienia się,
-- wpisy zostają takie same.

CREATE INDEX IF NOT EXISTS idx_dekret_dokument ON dekret (dokument_id);
