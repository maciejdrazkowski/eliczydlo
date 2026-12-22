-- Migracja 0481: jedna zbiorcza nota dostawcy do kilku nabyć z tą samą stawką.
--
-- Klucz z 0476 obejmował też korekty bez `koryguje_id`. Nota korygująca (np. rabat KOR/1 do dwóch faktur 23 %) mogła
-- więc skorygować tylko jedno nabycie z tą stawką, a drugie odmawiało jako duplikat. Nabycia i korekty mają teraz
-- osobne klucze. Nabycie to jeden wiersz na dokument i stawkę, jak dotąd. Korekta dostaje `koryguje_id` w kluczu,
-- więc ta sama nota wchodzi raz do każdego skorygowanego nabycia, a drugi raz do tego samego już nie. Wiersze jednej
-- noty z tego samego okresu sumuje `zgrupuj_dokumenty` w jeden wiersz JPK.

DROP INDEX uq_rejestr_vat_nabycie_towarow_aktywny;

CREATE UNIQUE INDEX uq_rejestr_vat_nabycie_towarow_aktywny
    ON rejestr_vat_nabycie_towarow (rodzaj, nr_kontrahenta, dowod, stawka_vat)
    WHERE wycofane_dnia IS NULL AND koryguje_id IS NULL;

CREATE UNIQUE INDEX uq_rejestr_vat_nabycie_towarow_korekta_aktywna
    ON rejestr_vat_nabycie_towarow (rodzaj, nr_kontrahenta, dowod, stawka_vat, koryguje_id)
    WHERE wycofane_dnia IS NULL AND koryguje_id IS NOT NULL;
