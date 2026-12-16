-- Pośrednik, agent albo zleceniobiorca z art. 2 pkt 25 lit. b ustawy o VAT, wskazany przez podatnika w profilu.
-- Dla takiego podatnika limit małego podatnika to 45 000 euro, a nie 2 000 000 euro. Program nie wnioskuje
-- tej cechy z PKD ani z faktur: odpowiada człowiek.
-- NULL to brak odpowiedzi (wiersze sprzed tej migracji): limit jak dotąd, bez zmiany wyniku.
ALTER TABLE profil_podatkowy ADD COLUMN posrednik_art2pkt25b INTEGER
    CHECK (posrednik_art2pkt25b IS NULL OR posrednik_art2pkt25b IN (0, 1));
