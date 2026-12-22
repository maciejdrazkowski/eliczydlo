-- Adres dostawcy spoza KSeF (K_5B w JPK_PKPiR). Program nie zgaduje adresu: faktura bez niego
-- dostaje odmowę przy generowaniu JPK_PKPiR, a `kpir zaksięguj adres-dostawcy` go uzupełnia.
-- Faktury z KSeF nie używają tej kolumny (adres kontrahenta idzie z cache kontrahentów).
ALTER TABLE faktura_zakupu ADD COLUMN sprzedawca_adres TEXT;
