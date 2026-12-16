-- Metoda kasowa (art. 21 ustawy o VAT) w profilu podatnika VAT czynnego.
--
-- NULL znaczy „nie wiadomo”: profil sprzed tej migracji albo profil, w którym
-- człowiek jeszcze nie odpowiedział. Program nie zakłada żadnej z dwóch
-- odpowiedzi (reguła twarda 5): faktura i JPK za okres z NULL są odmawiane z
-- komunikatem, który podaje polecenie wpisu. 1 = metoda kasowa, 0 = nie.
ALTER TABLE profil_podatkowy ADD COLUMN metoda_kasowa INTEGER
    CHECK (metoda_kasowa IS NULL OR metoda_kasowa IN (0, 1));
