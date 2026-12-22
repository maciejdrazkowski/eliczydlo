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
-- wystawioną po zapłacie faktury z odliczeniem.
-- Różnicę zwrotu z korekty po zapłacie rozlicza osobna operacja zwrotu albo dopłaty (`rozliczenie_*` i
-- `data_przeplywu`): dopiero ona zapisuje wiersz rejestru VAT. Dzień przepływu musi być znany, bo od niego
-- zależy okres odliczenia (art. 116 ust. 6a pkt 1 i ust. 6b). Numer korekty idzie z tej samej serii RR co
-- faktury, bo numer kolejny w roku jest jeden.
ALTER TABLE faktura_rr ADD COLUMN rodzaj TEXT NOT NULL DEFAULT 'faktura' CHECK (rodzaj IN ('faktura', 'korekta'));
ALTER TABLE faktura_rr ADD COLUMN korygowana_id INTEGER REFERENCES faktura_rr (id);
ALTER TABLE faktura_rr ADD COLUMN przyczyna_korekty TEXT;
ALTER TABLE faktura_rr ADD COLUMN oczywista_omylka INTEGER CHECK (oczywista_omylka IS NULL OR oczywista_omylka IN (0, 1));
ALTER TABLE faktura_rr ADD COLUMN po_zaplacie INTEGER CHECK (po_zaplacie IS NULL OR po_zaplacie IN (0, 1));
ALTER TABLE faktura_rr ADD COLUMN data_przeplywu TEXT CHECK (data_przeplywu IS NULL OR length(data_przeplywu) = 10);
ALTER TABLE faktura_rr ADD COLUMN wartosc_netto_przed TEXT;
ALTER TABLE faktura_rr ADD COLUMN kwota_zwrotu_przed TEXT;

-- Wiersz zakupu (`faktura_zakupu`) i decyzja rozliczenia korekty po zapłacie: korekta dostaje wiersz rejestru
-- VAT dopiero przy zwrocie albo dopłacie. `rozliczenie_prawo` i powód idą do wydruku i listy, tak jak przy zapłacie.
ALTER TABLE faktura_rr ADD COLUMN rozliczenie_zakup_id INTEGER REFERENCES faktura_zakupu (id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_faktura_rr_rozliczenie_zakup
    ON faktura_rr (rozliczenie_zakup_id)
    WHERE rozliczenie_zakup_id IS NOT NULL;

ALTER TABLE faktura_rr ADD COLUMN rozliczenie_prawo INTEGER CHECK (rozliczenie_prawo IS NULL OR rozliczenie_prawo IN (0, 1));
ALTER TABLE faktura_rr ADD COLUMN rozliczenie_rachunek TEXT
    CHECK (rozliczenie_rachunek IS NULL OR (length(rozliczenie_rachunek) = 26 AND rozliczenie_rachunek NOT GLOB '*[^0-9]*'));
ALTER TABLE faktura_rr ADD COLUMN rozliczenie_dokument TEXT
    CHECK (rozliczenie_dokument IS NULL OR length(trim(rozliczenie_dokument)) > 0);
ALTER TABLE faktura_rr ADD COLUMN rozliczenie_powod TEXT;

-- Nazwa i adres dostawcy (rolnika) z chwili wystawienia, drukowane z faktury. Starsze wiersze biorą dane
-- z bieżącego rejestru rolników: przed tą migracją wydruk czytał je zawsze z rolnika.
ALTER TABLE faktura_rr ADD COLUMN dostawca_nazwa TEXT;
ALTER TABLE faktura_rr ADD COLUMN dostawca_adres TEXT;

UPDATE faktura_rr
   SET dostawca_nazwa = (SELECT r.nazwa FROM rolnik_ryczaltowy r WHERE r.id = faktura_rr.rolnik_id),
       dostawca_adres = (SELECT r.adres FROM rolnik_ryczaltowy r WHERE r.id = faktura_rr.rolnik_id);

-- Faktury sprzed migracji 0244 nie mają wpisu „wystawienia”, a ich wiersz kosztu powstał przy zapłacie.
-- Ten wiersz jest tym samym kosztem netto, więc wiąże się go jako wystawienie, żeby korekta i ponowna zapłata
-- nie szukały wiersza, który już istnieje (UNIQUE na numerze KSeF).
UPDATE faktura_rr
   SET faktura_zakupu_wystawienia_id = faktura_zakupu_id
 WHERE faktura_zakupu_wystawienia_id IS NULL AND faktura_zakupu_id IS NOT NULL;
