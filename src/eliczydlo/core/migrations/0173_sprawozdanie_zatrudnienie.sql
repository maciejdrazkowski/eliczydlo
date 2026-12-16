-- Migracja 0173: średnioroczne zatrudnienie w przeliczeniu na pełne etaty z oświadczenia
-- kierownika, dla progów jednostki mikro i małej (art. 3 ust. 1 pkt 1a i 1b ustawy
-- o rachunkowości) oraz badania (art. 64 ust. 1 pkt 4).
--
-- Źródłem jest kartoteka płac, gdy ma umowy o pracę w okresie. Ten wiersz to źródło
-- zastępcze, dla okresów bez kartoteki. Brak i wiersza, i kartoteki to odmowa
-- sprawozdania, a nie zero: zero etatów to wartość, której program nie zgaduje.

BEGIN;

CREATE TABLE sprawozdanie_zatrudnienie (
    okres_id INTEGER PRIMARY KEY REFERENCES okres_obrotowy(id),
    zatrudnienie TEXT NOT NULL CHECK (CAST(zatrudnienie AS REAL) >= 0),
    oswiadczyl TEXT NOT NULL CHECK (trim(oswiadczyl) <> ''),
    oswiadczenie_data TEXT NOT NULL CHECK (date(oswiadczenie_data) IS oswiadczenie_data),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

COMMIT;
