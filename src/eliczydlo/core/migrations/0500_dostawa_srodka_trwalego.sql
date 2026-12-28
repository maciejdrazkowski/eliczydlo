-- Migracja 0500: flaga dostawy własnego środka trwałego (art. 113 ust. 2 pkt 3 ustawy o VAT) na fakturze sprzedaży.
--
-- Flaga nie wynika z pozycji faktury, więc program jej nie zgaduje: wystawiający ją zaznacza. Kolumna nie ma
-- wartości domyślnej. Faktury sprzed migracji dostają NULL, czyli brak odpowiedzi, a nie „nie”. Brak odpowiedzi
-- nie wyłącza sprzedaży z limitu i jest widoczny jako brak.
-- Nie używa się `zbycie_srodka_trwalego` (zawieszenie działalności), bo ta flaga obejmuje też wyposażenie,
-- którego art. 113 nie wyłącza.

ALTER TABLE faktura_sprzedazy ADD COLUMN dostawa_srodka_trwalego INTEGER
    CHECK (dostawa_srodka_trwalego IS NULL OR dostawa_srodka_trwalego IN (0, 1));
