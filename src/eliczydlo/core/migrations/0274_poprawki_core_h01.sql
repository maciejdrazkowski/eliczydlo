-- Migracja 0274: poprawki z recenzji modułu core (paczka H01).
--
-- Faktura VAT RR (`faktura_rr`) dostaje klasę lub jakość produktu, obowiązkowy element z art. 116
-- ust. 2 pkt 6 ustawy o VAT. Wiersze sprzed migracji mają NULL: program nie zgaduje klasy.

BEGIN;

ALTER TABLE faktura_rr ADD COLUMN klasa_jakosc TEXT
    CHECK (klasa_jakosc IS NULL OR length(trim(klasa_jakosc)) > 0);

COMMIT;
