-- Kwota należności z umowy zlecenia, umowy o dzieło albo powołania (art. 30 ust. 1 pkt 5a ustawy o PIT): próg 200 zł
-- liczy się od niej, a nie od pozycji. Trzy stany: kwota podana; „umowa nie określa kwoty” (np. stawka godzinowa);
-- brak odpowiedzi (wiersze sprzed tej migracji: oba pola NULL). Kwota i „nie określa” wykluczają się.
-- Flagę ryczałtu zapisaną przy pozycji zakłada 0404.
ALTER TABLE umowa_placowa ADD COLUMN kwota_naleznosci TEXT
    CHECK (kwota_naleznosci IS NULL
           OR (kwota_naleznosci GLOB '[0-9]*' AND rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo', 'powolanie')));

ALTER TABLE umowa_placowa ADD COLUMN nie_okresla_kwoty INTEGER
    CHECK (nie_okresla_kwoty IS NULL
           OR (nie_okresla_kwoty = 1 AND kwota_naleznosci IS NULL
               AND rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo', 'powolanie')));
