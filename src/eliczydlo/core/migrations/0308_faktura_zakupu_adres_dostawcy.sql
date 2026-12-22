-- Adres dostawcy zagranicznego z faktury zakupu spoza KSeF (JPK_PKPiR, K_7 wiersza kontrahenta
-- zagranicznego). Nazwa dostawcy jest w `sprzedawca_nazwa` (migracja 0002), kraj i numer VAT w 0050.
-- Stare wiersze mają NULL: JPK odmówi dla nich z komunikatem, a program nie uzupełnia adresu sam.
ALTER TABLE faktura_zakupu ADD COLUMN dostawca_adres TEXT;
