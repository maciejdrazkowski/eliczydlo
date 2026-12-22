-- Czy w roku rozpoczęcia działalności albo w dwóch latach przed nim podatnik albo małżonek (we wspólności
-- majątkowej) prowadził działalność gospodarczą (art. 22k ust. 11 ustawy o PIT, przez art. 44 ust. 3h).
-- Ten warunek wyłącza nowego przedsiębiorcę z zaliczek kwartalnych, chyba że jest małym podatnikiem.
-- NULL to brak odpowiedzi (wiersze sprzed tej migracji): program odmawia zaliczek kwartalnych w roku
-- rozpoczęcia, zamiast założyć „nie”. Program nie wnioskuje tej cechy z przeszłości, odpowiada człowiek.
ALTER TABLE profil_podatkowy ADD COLUMN wczesniejsza_dzialalnosc INTEGER
    CHECK (wczesniejsza_dzialalnosc IS NULL OR wczesniejsza_dzialalnosc IN (0, 1));
