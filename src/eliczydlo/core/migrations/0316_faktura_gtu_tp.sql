-- GTU i TP wybrane przy wystawieniu faktury sprzedaży. Dokończenie dekretacji dotąd zasilało rejestr
-- VAT wartościami domyślnymi, bo wybór z wystawienia nie był nigdzie zapisany.
--
-- NULL znaczy: nie zapisano, czyli faktura wystawiona przed tą migracją. Dokończenie takiej faktury
-- odmawia, zamiast zgadywać oznaczenia. Wystawienie zapisuje obie kolumny zawsze ('' i 0 znaczą: nie dotyczy).
ALTER TABLE faktura_sprzedazy ADD COLUMN gtu TEXT;

ALTER TABLE faktura_sprzedazy ADD COLUMN tp INTEGER CHECK (tp IN (0, 1));
