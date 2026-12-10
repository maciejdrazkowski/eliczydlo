-- Migracja 0103: kwota zasiłku dla bezrobotnych po zaliczce na PIT przy odpowiedzi „tak” (art. 17c ust. 6 ustawy
-- o świadczeniach rodzinnych, t.j. Dz.U. 2026 poz. 1240). Program liczy z niej różnicę do świadczenia rodzicielskiego,
-- więc kwota zostaje w wierszu obok odpowiedzi, żeby dało się ją sprawdzić po zapisie.
-- Kolumna wypełnia się tylko przy odpowiedzi „tak”; NULL dla pozostałych wierszy i dla wierszy sprzed migracji.
-- Kwota jest tekstem z dwoma miejscami po przecinku, tak jak kwota zasiłku w tej tabeli.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN kwota_zasilku_bezrobotnego TEXT
    CHECK (kwota_zasilku_bezrobotnego IS NULL OR pobiera_zasilek_dla_bezrobotnych IS 1);

COMMIT;
