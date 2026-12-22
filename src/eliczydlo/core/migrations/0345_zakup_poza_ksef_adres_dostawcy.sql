-- Adres dostawcy spoza KSeF (K_5B w JPK_PKPiR). Program nie zgaduje adresu: faktura bez niego
-- dostaje odmowę przy generowaniu JPK_PKPiR, a `kpir zaksięguj adres-dostawcy` go uzupełnia.
-- Faktury z KSeF nie używają tej kolumny (adres kontrahenta idzie z cache kontrahentów).
ALTER TABLE faktura_zakupu ADD COLUMN sprzedawca_adres TEXT;

-- Kwota należności z umowy zlecenia albo dzieła (art. 30 ust. 1 pkt 5a ustawy o PIT): próg 200 zł liczy się od niej,
-- a nie od pozycji. Trzy stany: kwota podana; „umowa nie określa kwoty” (np. stawka godzinowa); brak odpowiedzi
-- (wiersze sprzed tej migracji: oba pola NULL). Kwota i „nie określa” wykluczają się.
ALTER TABLE umowa_placowa ADD COLUMN kwota_naleznosci TEXT
    CHECK (kwota_naleznosci IS NULL
           OR (kwota_naleznosci GLOB '[0-9]*' AND rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo')));

ALTER TABLE umowa_placowa ADD COLUMN nie_okresla_kwoty INTEGER
    CHECK (nie_okresla_kwoty IS NULL
           OR (nie_okresla_kwoty = 1 AND kwota_naleznosci IS NULL AND rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo')));

-- Flaga ryczałtu 12 % zapisana przy liczeniu pozycji (art. 30 ust. 1 pkt 5a). NULL to pozycja sprzed tej migracji:
-- czytana regułą, według której ją liczono, czyli bez kwoty z umowy, której wtedy nie było.
ALTER TABLE pozycja_listy_plac ADD COLUMN ryczalt_zlecenia INTEGER
    CHECK (ryczalt_zlecenia IS NULL OR ryczalt_zlecenia IN (0, 1));
