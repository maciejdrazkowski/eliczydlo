-- Migracja 0013: ewidencja FAKTYCZNYCH wpłat składki zdrowotnej i
-- zaliczek na PIT-36L.
--
-- Do tej migracji program nie miał żadnego źródła danych o wpłatach.
-- Wydruki pokazywały składkę i zaliczki NALEŻNE, wyliczone z księgi, i
-- traktowały je jak zapłacone. Od podstawy zaliczki wolno odliczyć
-- wyłącznie składkę faktycznie ZAPŁACONĄ (art. 30c ust. 2 ustawy o PIT),
-- więc przy niezapłaconej składce i dodatnim dochodzie odliczenie było
-- zawyżone, a zaliczka do wpłaty zaniżona.
--
-- Dlaczego osobna tabela, a nie kolumna przy czymkolwiek istniejącym:
-- wpłata nie jest zdarzeniem księgi (składka zdrowotna liniowca NIE jest
-- kosztem uzyskania przychodu i nie wchodzi do KPIR, a zaliczka na PIT
-- tym bardziej). To rejestr pomocniczy obok księgi, nie jej część.
--
-- Data wpłaty jest dniem OBCIĄŻENIA RACHUNKU, nie dniem, za który
-- składka się należy — odliczenie działa kasowo, więc składka za grudzień
-- zapłacona w styczniu odlicza się w roku, w którym wyszła z rachunku.
-- Stąd DWIE osobne daty w jednym wierszu: `data_wplaty` (kiedy zapłacono,
-- rozstrzyga o odliczeniu) i `okres` (za co zapłacono, rozstrzyga o tym,
-- czy któryś miesiąc jest nieopłacony).
--
-- Kwota jako TEXT (Decimal), nigdy REAL, ta sama
-- reguła, którą migracja 0009 naprawiała wstecz dla `faktura_zakupu`.
--
-- Wiele wierszy na ten sam (rodzaj, okres) jest DOZWOLONE — wpłata
-- częściowa albo dopłata odsetek osobnym przelewem to normalny przypadek,
-- a nie błąd. Kwoty za okres się sumują.

CREATE TABLE wplata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('skladka_zdrowotna', 'zaliczka_pit')),
    data_wplaty TEXT NOT NULL CHECK (length(data_wplaty) = 10),
    okres TEXT NOT NULL CHECK (length(okres) = 7),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Odliczenie i suma zapłaconych zaliczek pytają zawsze o zakres dat wpłaty
-- w obrębie rodzaju — to jest ten indeks.
CREATE INDEX idx_wplata_rodzaj_data ON wplata (rodzaj, data_wplaty);

-- Uzgodnienie „za które miesiące nie zapłacono" pyta o rodzaj i okres.
CREATE INDEX idx_wplata_rodzaj_okres ON wplata (rodzaj, okres);
