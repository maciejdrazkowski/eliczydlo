-- Potwierdzenie wywozu poza UE (art. 2 pkt 8 lit. a ustawy o VAT) dla eksportu 0 EX do nabywcy z UE. Program nie zgaduje
-- miejsca wysyłki, więc bez tej flagi taka faktura się nie wystawi. Stare wiersze dostają 0: zasada ogólna.
--
-- Adres dostawcy spoza KSeF zapisuje migracja 0345, a znacznik usługi z art. 19a ust. 5 pkt 4 migracja 0340,
-- więc ten plik ich nie powtarza.
ALTER TABLE faktura_sprzedazy ADD COLUMN potwierdzenie_wywozu INTEGER NOT NULL DEFAULT 0
    CHECK (potwierdzenie_wywozu IN (0, 1));

-- Okres rozliczeniowy usługi z art. 19a ust. 5 pkt 4 (art. 106i ust. 8 ustawy o VAT): jawny początek
-- i koniec, `OkresFa/P_6_Od` i `P_6_Do`. NULL dla faktur bez okresu, także dla starych wierszy, których XML jest źródłem.
-- Program nie zgaduje okresu, więc brak okresu przy usłudze z ust. 5 pkt 4 odmawia przed rezerwacją numeru.
ALTER TABLE faktura_sprzedazy ADD COLUMN okres_od TEXT NULL;
ALTER TABLE faktura_sprzedazy ADD COLUMN okres_do TEXT NULL;

-- Usługa albo dostawa z art. 19a ust. 3 i 4 rozliczana okresami (art. 106i ust. 8 ustawy o VAT). Flagę wskazuje
-- człowiek, program jej nie wyprowadza z `OkresFa`: z samej obecności okresu nie wynika ust. 5 pkt 4.
ALTER TABLE faktura_sprzedazy ADD COLUMN usluga_art19a_ust3_4 INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_art19a_ust3_4 IN (0, 1));

-- Jawna reguła okresu szablonu cyklicznego: użytkownik wybiera ją przy zakładaniu szablonu. `miesiac_sprzedazy` to
-- kalendarzowy miesiąc daty sprzedaży. NULL przy usłudze z ust. 5 pkt 4 szablon odmawia, a program nie zgaduje okresu.
ALTER TABLE szablon_cykliczny ADD COLUMN okres_regula TEXT NULL
    CHECK (okres_regula IS NULL OR okres_regula IN ('miesiac_sprzedazy'));

ALTER TABLE szablon_cykliczny ADD COLUMN usluga_art19a_ust3_4 INTEGER NOT NULL DEFAULT 0
    CHECK (usluga_art19a_ust3_4 IN (0, 1));
