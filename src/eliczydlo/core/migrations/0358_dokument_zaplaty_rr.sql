-- Migracja 0358 (gałąź W58): identyfikator dokumentu zapłaty faktury VAT RR (art. 116 ust. 6 pkt 3 ustawy o VAT).
--
-- Zwrot wchodzi do odliczenia także wtedy, gdy na fakturze potwierdzającej nabycie podano dane identyfikacyjne
-- dokumentu stwierdzającego zapłatę. Program zapisuje ten identyfikator przy zapłacie i drukuje go na fakturze.
-- Kolumna jest pusta dla faktur bez zapłaty i dla zapłat bez identyfikatora.

ALTER TABLE faktura_rr ADD COLUMN dokument_zaplaty TEXT
    CHECK (dokument_zaplaty IS NULL OR length(trim(dokument_zaplaty)) > 0);
