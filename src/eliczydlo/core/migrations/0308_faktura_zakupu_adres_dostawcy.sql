-- Potwierdzenie wywozu poza UE (art. 2 pkt 8 lit. a ustawy o VAT) dla eksportu 0 EX do nabywcy z UE. Program nie zgaduje
-- miejsca wysyłki, więc bez tej flagi taka faktura się nie wystawi. Stare wiersze dostają 0: zasada ogólna.
--
-- Adres dostawcy spoza KSeF zapisuje migracja 0345, a znacznik usługi z art. 19a ust. 5 pkt 4 migracja 0340,
-- więc ten plik ich nie powtarza.
ALTER TABLE faktura_sprzedazy ADD COLUMN potwierdzenie_wywozu INTEGER NOT NULL DEFAULT 0
    CHECK (potwierdzenie_wywozu IN (0, 1));
