-- Czy zapłata za fakturę zakupu poszła w mechanizmie podzielonej płatności (art. 108a ust. 1a
-- ustawy o VAT). Kolumna nie ma wartości domyślnej: NULL znaczy „nie rozstrzygnięto”, a program
-- nie zgaduje tej odpowiedzi. Wartość 1 albo 0 pochodzi z opisu wyciągu (podpole /VAT/) albo
-- z odpowiedzi człowieka przy zatwierdzeniu dopasowania.
ALTER TABLE wyciag_pozycja ADD COLUMN zaplata_mpp INTEGER CHECK (zaplata_mpp IN (0, 1));
