-- Adres dostawcy zagranicznego z faktury zakupu spoza KSeF (JPK_PKPiR, K_7 wiersza kontrahenta
-- zagranicznego). Nazwa dostawcy jest w `sprzedawca_nazwa` (migracja 0002), kraj i numer VAT w 0050.
-- Stare wiersze mają NULL: JPK odmówi dla nich z komunikatem, a program nie uzupełnia adresu sam.
ALTER TABLE faktura_zakupu ADD COLUMN dostawca_adres TEXT;

-- Usługi i dostawy z art. 19a ust. 5 pkt 4 (najem, dzierżawa, leasing, media, telekomunikacja, ochrona,
-- stała obsługa prawna i biurowa, energia i gaz): obowiązek powstaje z wystawieniem faktury, najpóźniej
-- z upływem terminu płatności (ust. 5 pkt 4 i ust. 7). Flaga niesie to na fakturze i w szablonie cyklicznym,
-- bo okres VAT i wyjątek z art. 106i ust. 8 zależą od niej. Stare wiersze dostają 0: zasada ogólna.
ALTER TABLE faktura_sprzedazy ADD COLUMN okresowa_ust5_pkt4 INTEGER NOT NULL DEFAULT 0
    CHECK (okresowa_ust5_pkt4 IN (0, 1));
ALTER TABLE szablon_cykliczny ADD COLUMN okresowa_ust5_pkt4 INTEGER NOT NULL DEFAULT 0
    CHECK (okresowa_ust5_pkt4 IN (0, 1));
ALTER TABLE plan_faktury ADD COLUMN okresowa_ust5_pkt4 INTEGER NOT NULL DEFAULT 0
    CHECK (okresowa_ust5_pkt4 IN (0, 1));
