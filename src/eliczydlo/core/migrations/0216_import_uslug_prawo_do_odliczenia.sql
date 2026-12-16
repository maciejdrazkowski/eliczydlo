-- Migracja 0216: prawo do odliczenia VAT przy imporcie usług (art. 28b, art. 17 ust. 1 pkt 4 i 5 ustawy o VAT).
--
-- Do tej migracji K_42/K_43 z importu usług szły zawsze z pełnym VAT (`prawo_do_odliczenia = 'pelne'` na sztywno),
-- a użytkownik nie mógł wskazać ani 50 % z art. 86a, ani proporcji z art. 90, ani braku prawa z art. 88.
-- Wybór przechowuje faktura spoza KSeF (dokument, z którego program liczy import), tak jak
-- `usluga_zwolniona` i `vat_obcy_do_kosztow`. Kolumny są NULL dla faktur dodanych przed migracją: program nie
-- zgaduje prawa, więc JPK za okres takiej faktury odmawia, dopóki człowiek go nie uzupełni
-- (`rejestr-vat import-uslug-odliczenie`). Wiersz `rejestr_vat_zakup` zapisany przed migracją zostaje
-- bez zmian, a JPK za jego okres odmawia, dopóki faktura nie ma wyboru.
--
-- Kolumny dodajemy przez ALTER, bez przebudowy `faktura_zakupu`, bo na nią wskazują klucze obce.

BEGIN;

ALTER TABLE faktura_zakupu ADD COLUMN prawo_do_odliczenia_importu TEXT
    CHECK (prawo_do_odliczenia_importu IN ('pelne', 'czesciowe', 'brak'));

ALTER TABLE faktura_zakupu ADD COLUMN proporcja_odliczenia_importu TEXT
    CHECK (proporcja_odliczenia_importu IS NULL OR prawo_do_odliczenia_importu = 'czesciowe');

COMMIT;
