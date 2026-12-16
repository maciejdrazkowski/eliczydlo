-- Migracja 0217: przychód z wpłaty PPK pracodawcy liczy się w miesiącu przekazania wpłaty.
--
-- Wpłata podstawowa finansowana przez podmiot zatrudniający to przychód pracownika (art. 12 ust. 1
-- ustawy o PIT), a przychód powstaje, gdy pieniądze są otrzymane albo postawione do dyspozycji
-- (art. 11 ust. 1 ustawy o PIT). Wpłata przekazywana jest do instytucji finansowej do 15. dnia
-- miesiąca następującego po miesiącu obliczenia (art. 28 ust. 4 ustawy o PPK).
--
-- `data_przekazania_ppk` to dzień przekazania wpłat tej listy do instytucji finansowej. Brak daty
-- znaczy przyjęcie terminu z ustawy (miesiąc po wypłacie). `ppk_od_nastepnego` odróżnia listy liczone
-- według tej zasady od list sprzed migracji, które wliczały wpłatę w miesiąc wypłaty; tych nie
-- przelicza się. `ppk_przychod` na pozycji to przychód PPK, który ta pozycja wnosi do podstawy zaliczki,
-- limitu zwolnienia z art. 21 ust. 1 pkt 148 i 152–154 oraz do PIT-11 roku wypłaty tej listy.
-- Dla pozycji sprzed migracji przychód został wliczony w miesiącu wypłaty, więc kopiujemy wpłatę
-- do `ppk_przychod`, żeby sumy roku i PIT-11 się nie zmieniły.

BEGIN;

ALTER TABLE lista_plac ADD COLUMN data_przekazania_ppk TEXT
    CHECK (data_przekazania_ppk IS NULL OR date(data_przekazania_ppk) IS data_przekazania_ppk);

ALTER TABLE lista_plac ADD COLUMN ppk_od_nastepnego INTEGER NOT NULL DEFAULT 0
    CHECK (ppk_od_nastepnego IN (0, 1));

ALTER TABLE pozycja_listy_plac ADD COLUMN ppk_przychod TEXT NOT NULL DEFAULT '0'
    CHECK (ppk_przychod GLOB '[0-9]*');

UPDATE pozycja_listy_plac SET ppk_przychod = ppk_pracodawcy;

COMMIT;
