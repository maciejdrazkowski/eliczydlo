-- Migracja 0260: zbiór, do którego należy pozycja spisu z natury.
--
-- POWÓD. Jedna lista pozycji służyła jako remanent KPiR i jako spis VAT, choć to dwa różne zbiory.
-- Remanent KPiR to towary z § 20 rozporządzenia DU/2025/1299, a spis VAT (art. 14 ust. 5 ustawy o VAT)
-- obejmuje też wyposażenie i środki trwałe z odliczonym VAT. Składnik spoza remanentu zawyżał więc
-- wartość remanentu i dochód. Kolumna mówi, do którego zbioru składnik należy: `remanent` (tylko KPiR,
-- bez stawki), `spis_vat` (tylko spis VAT) albo `oba`. Stawka VAT jest wtedy i tylko wtedy, gdy zbiór
-- to `spis_vat` albo `oba` (pilnuje `kpir.model.PozycjaRemanentu`).
--
-- Dotychczasowe pozycje: bez stawki były tylko w remanencie, a ze stawką (zapis spisu z dnia
-- zakończenia, migracja 0189) wchodziły w remanent i w spis VAT.

ALTER TABLE pozycja_remanentu ADD COLUMN zbior TEXT
    CHECK (zbior IN ('remanent', 'spis_vat', 'oba'));

UPDATE pozycja_remanentu
   SET zbior = CASE WHEN stawka_vat IS NULL THEN 'remanent' ELSE 'oba' END;
