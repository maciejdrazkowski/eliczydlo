-- Migracja 0492: korekta wartości początkowej środka o różnicę kursową zapłaty przed jego przyjęciem
-- (art. 22g ust. 5 ustawy o PIT).
--
-- Wiersz różnicy zapisuje kwotę faktycznie doliczoną do `srodek_trwaly.wartosc_poczatkowa` i id tego środka.
-- Poprawka, cofnięcie i wycofanie dostawy odejmują dokładnie tę zapisaną kwotę, a nie liczą jej od nowa,
-- więc późniejsza zmiana wartości faktury nie zmienia tego, co już wpisano do środka.
--
-- NULL w obu kolumnach oznacza, że środka nie korygowano: różnica zero, wiersz sprzed tej migracji albo środek
-- z odpisami, którego korektę robi człowiek. Stare wiersze nie są przeliczane ani zmieniane.

ALTER TABLE roznica_kursowa ADD COLUMN korekta_srodka TEXT;
ALTER TABLE roznica_kursowa ADD COLUMN korekta_srodka_id INTEGER REFERENCES srodek_trwaly (id);
