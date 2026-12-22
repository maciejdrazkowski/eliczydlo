-- Migracja 0435: dwie kolumny dla korekt VAT środków trwałych i pojazdów.
--
-- Są w osobnej migracji, bo 0335 (numer pojazdu, podstawa pełnego odliczenia, rodzaj wiersza) jest już
-- zastosowana w bazach na scal-08. Zmiana jej treści nie dotarłaby do tych baz, a kolumny by tam nie powstały.
-- Żadna migracja między 0335 a tą nie przebudowuje `faktura_zakupu` ani `rejestr_vat_zmiana_przeznaczenia`,
-- więc dopisanie kolumn tutaj nie gubi danych.

BEGIN;

-- Dzień złożenia aktualizacji VAT-26 przy zmianie na pełne z ewidencją (art. 86a ust. 14 ustawy o VAT).
-- Spóźniona informacja odsuwa skutek zmiany do pierwszego dnia miesiąca złożenia (ust. 13). NULL dla innych zmian.
ALTER TABLE rejestr_vat_zmiana_przeznaczenia ADD COLUMN data_zlozenia_vat26 TEXT
    CHECK (data_zlozenia_vat26 IS NULL OR date(data_zlozenia_vat26) IS data_zlozenia_vat26);

-- Flaga środka zakupu bez wiersza rejestru VAT: nieczynny (jego VAT idzie w VAT-9M) albo usługa zwolniona
-- u usługodawcy (art. 17 ust. 1k ustawy o VAT). Skrzynka i przyjęcie środka czytają ją z faktury, bo wiersza
-- rejestru tu nie ma. Dla pozostałych faktur 0.
ALTER TABLE faktura_zakupu ADD COLUMN srodek_trwaly_bez_rejestru INTEGER NOT NULL DEFAULT 0
    CHECK (srodek_trwaly_bez_rejestru IN (0, 1));

COMMIT;
