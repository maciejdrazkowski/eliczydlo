-- Straty z lat ubiegłych: czy przed programem użyto już odliczenia jednorazowego (art. 9 ust. 3 pkt 2).
-- 1 = tak (jednorazowe wykorzystane, w programie wolno tylko do udziału z pkt 1), 0 = nie.
-- NULL = wiersz zapisany przed tą migracją, odpowiedzi nie ma. Program nie zgaduje: odliczenie
-- jednorazowe takiej straty odmawia, dopóki strata nie zostanie wpisana ponownie z odpowiedzią.

ALTER TABLE strata_z_lat ADD COLUMN jednorazowe_przed_programem INTEGER
    CHECK (jednorazowe_przed_programem IS NULL OR jednorazowe_przed_programem IN (0, 1));
