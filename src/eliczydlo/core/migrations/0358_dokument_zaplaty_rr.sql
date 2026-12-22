-- Migracja 0358 (gałąź W58): identyfikator dokumentu zapłaty faktury VAT RR (art. 116 ust. 6 pkt 3 ustawy o VAT).
--
-- Zwrot wchodzi do odliczenia także wtedy, gdy na fakturze potwierdzającej nabycie podano dane identyfikacyjne
-- dokumentu stwierdzającego zapłatę. Program zapisuje ten identyfikator przy zapłacie i drukuje go na fakturze.
-- Kolumna jest pusta dla faktur bez zapłaty i dla zapłat bez identyfikatora.

ALTER TABLE faktura_rr ADD COLUMN dokument_zaplaty TEXT
    CHECK (dokument_zaplaty IS NULL OR length(trim(dokument_zaplaty)) > 0);

-- Faktura VAT RR KOREKTA (art. 116 ust. 5d–5f ustawy o VAT) to wiersz tej tabeli z `rodzaj = 'korekta'`.
-- Korekta niesie NOWE wartości, a `korygowana_id` wskazuje fakturę pierwotną; `wartosc_netto_przed` i
-- `kwota_zwrotu_przed` to wartości sprzed korekty, potrzebne do wydruku. `po_zaplacie` odróżnia korektę
-- wystawioną po zapłacie (zmienia KPiR i rejestr), a `data_przeplywu` to dzień zwrotu albo dopłaty różnicy,
-- od którego zależy okres odliczenia (art. 116 ust. 6a pkt 1 i ust. 6b). Numer korekty idzie z tej samej
-- serii RR co faktury, bo numer kolejny w roku jest jeden.
ALTER TABLE faktura_rr ADD COLUMN rodzaj TEXT NOT NULL DEFAULT 'faktura' CHECK (rodzaj IN ('faktura', 'korekta'));
ALTER TABLE faktura_rr ADD COLUMN korygowana_id INTEGER REFERENCES faktura_rr (id);
ALTER TABLE faktura_rr ADD COLUMN przyczyna_korekty TEXT;
ALTER TABLE faktura_rr ADD COLUMN oczywista_omylka INTEGER CHECK (oczywista_omylka IS NULL OR oczywista_omylka IN (0, 1));
ALTER TABLE faktura_rr ADD COLUMN po_zaplacie INTEGER CHECK (po_zaplacie IS NULL OR po_zaplacie IN (0, 1));
ALTER TABLE faktura_rr ADD COLUMN data_przeplywu TEXT CHECK (data_przeplywu IS NULL OR length(data_przeplywu) = 10);
ALTER TABLE faktura_rr ADD COLUMN wartosc_netto_przed TEXT;
ALTER TABLE faktura_rr ADD COLUMN kwota_zwrotu_przed TEXT;
