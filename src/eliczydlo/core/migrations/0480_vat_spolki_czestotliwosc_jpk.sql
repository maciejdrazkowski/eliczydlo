-- Migracja 0480: częstotliwość JPK i metoda kasowa w kartotece statusu VAT spółki.
--
-- Kartoteka spółki (0093) niosła tylko status VAT. Przez to JPK_V7M i JPK_V7K spółki nie miały
-- skąd wziąć częstotliwości, a odpowiedź o metodę kasową program czytał tylko z `profil_podatkowy`,
-- którego spółka nie może założyć. Oba pola opisują VAT podmiotu, więc wchodzą do kartoteki.
--
-- Wiersze sprzed migracji dostają NULL. Brak odpowiedzi to stan, którego program nie zgaduje:
-- odmawia, dopóki `vat-spolki popraw` nie uzupełni pól. Wymóg „przy statusie czynny są wymagane”
-- pilnuje usługa `uslugi.vat_spolki`, a nie CHECK: zależy od statusu, a tabela ma tylko wartości.

ALTER TABLE profil_vat_spolki ADD COLUMN czestotliwosc_jpk TEXT
    CHECK (czestotliwosc_jpk IS NULL OR czestotliwosc_jpk IN ('miesieczna', 'kwartalna'));

ALTER TABLE profil_vat_spolki ADD COLUMN metoda_kasowa INTEGER
    CHECK (metoda_kasowa IS NULL OR metoda_kasowa IN (0, 1));
