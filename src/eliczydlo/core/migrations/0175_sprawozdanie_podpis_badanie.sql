-- Migracja 0175: podpis sprawozdania finansowego (art. 52 ust. 2), data sporządzenia
-- sprawozdania z działalności (art. 49 ust. 1) i umowa z firmą audytorską przed
-- zatwierdzeniem (art. 53 ust. 1a, art. 64 ust. 1 pkt 4).
--
-- Każde z tych zdarzeń wykonuje człowiek, więc program trzyma tylko fakt: kto i kiedy.
-- Brak wiersza to pozycja braku w wykazie przed zatwierdzeniem, a nie domyślna data.
-- Firma i data umowy idą razem: umowa bez firmy albo firma bez daty to niepełny fakt.

BEGIN;

CREATE TABLE sprawozdanie_podpis (
    okres_id INTEGER PRIMARY KEY REFERENCES okres_obrotowy(id),
    podpisal TEXT NOT NULL CHECK (trim(podpisal) <> ''),
    data_podpisu TEXT NOT NULL CHECK (date(data_podpisu) IS data_podpisu),
    dzialalnosc_data TEXT
        CHECK (dzialalnosc_data IS NULL OR date(dzialalnosc_data) IS dzialalnosc_data),
    badanie_firma TEXT CHECK (badanie_firma IS NULL OR trim(badanie_firma) <> ''),
    badanie_umowa_data TEXT
        CHECK (badanie_umowa_data IS NULL OR date(badanie_umowa_data) IS badanie_umowa_data),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK ((badanie_firma IS NULL) = (badanie_umowa_data IS NULL))
);

COMMIT;
