-- Migracja 0012: `kontrahenci_cache.status_vat` — brak: kontrakt wymaga zapisu
-- (nazwa, adres, status VAT, data weryfikacji). Migracja 0010 zapisywała
-- WYŁĄCZNIE adres — `kontrahenci.bialalista.sprawdz()` zwraca status VAT
-- (`WynikWeryfikacji.status_vat`) od początku, ale `kontrahenci.cache.zapisz()`
-- go odrzucał. Kolumna dodana jako NULLABLE (ALTER TABLE ADD COLUMN,
-- bez przebudowy tabeli — SQLite obsługuje to wprost dla kolumny bez
-- NOT NULL bez DEFAULT), żeby wiersze zapisane przed tą migracją (na
-- dziś: żadne na produkcji, ale zasada dotyczy każdej bazy) zostały
-- czytelne z `status_vat = NULL` zamiast wymagać backfillu, którego
-- program i tak nie potrafi wykonać (stary zapis nie niósł tej wartości).

ALTER TABLE kontrahenci_cache ADD COLUMN status_vat TEXT;
