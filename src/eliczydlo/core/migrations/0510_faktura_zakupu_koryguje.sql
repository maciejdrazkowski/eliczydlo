-- Nota korygująca import usług spoza KSeF jest osobnym wierszem `faktura_zakupu` z ujemnym netto i podatkiem.
-- Kolumna wskazuje fakturę pierwotną. Wiersze zapisane przed migracją dostają NULL: są zwykłymi fakturami.
ALTER TABLE faktura_zakupu ADD COLUMN koryguje_faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id);
