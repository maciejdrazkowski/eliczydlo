-- Data otrzymania informacji o obowiązku przekazania schematu (art. 86c § 5 Ordynacji w brzmieniu od 1.10.2026,
-- DU/2026/846 art. 1 pkt 26 lit. d). Korzystający poinformowany przez promotora po upływie 30 dni z art. 86c § 1
-- przekazuje informację niezwłocznie, nie później niż w 14 dni od TEJ daty. Kolumna dotyczy wyłącznie tego
-- przypadku. Wiersze sprzed migracji mają NULL: program nie zgaduje daty otrzymania, tylko prosi o nią.
-- Zasadę „tylko dla korzystającego poinformowanego o obowiązku” pilnuje usługa `uslugi.ordynacja`, a nie CHECK,
-- bo wiersze sprzed migracji już ją łamią (NULL) i CHECK z ograniczeniem wsteczne nie przejdzie.

ALTER TABLE mdr_informacja ADD COLUMN otrzymano TEXT
    CHECK (otrzymano IS NULL OR length(otrzymano) = 10);
