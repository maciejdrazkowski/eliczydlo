-- Migracja 0486: data zapłaty nabycia z UE (WNT) i importu towarów na metodzie kasowej (art. 86 ust. 10e ustawy o VAT).
--
-- Przy metodzie kasowej VAT od nabycia z prawem do odliczenia wolno odliczyć dopiero w rozliczeniu za okres zapłaty,
-- więc program musi znać dzień zapłaty, żeby wpisać nabycie zapłacone w kwartale dnia obowiązku. NULL znaczy „nie
-- podano”. Wiersze zapisane przed tą migracją dostają NULL: ich zapłaty program nie zna i nie zgaduje jej z innych danych.

-- `IS`, nie `=`: dla daty spoza kalendarza date() daje NULL, a CHECK z wynikiem NULL przepuszcza wiersz.
ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN data_zaplaty TEXT
    CHECK (data_zaplaty IS NULL OR date(data_zaplaty) IS data_zaplaty);
