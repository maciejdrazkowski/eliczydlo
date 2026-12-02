-- Migracja 0014: znacznik próby wysyłki do KSeF.
--
-- Wysyłki faktury do KSeF nie da się wycofać. Baza może zostać wycofana,
-- KSeF nie — więc każdy stan, w którym program NIE WIE, czy wysyłka
-- doszła, kończy się jednym z dwóch złych wyjść: ponowną wysyłką tej
-- samej faktury (duplikat w rejestrze krajowym) albo cichym porzuceniem
-- faktury, która w KSeF już jest.
--
-- Do tej migracji program nie miał czym odróżnić tych przypadków.
-- `faktura_sprzedazy.status` przechodził z 'robocza' prosto na
-- 'wyslana'/'przyjeta' w jednej transakcji PO powrocie z sieci. Proces
-- przerwany w trakcie żądania HTTP zostawiał więc status 'robocza' —
-- nieodróżnialny od faktury, która nigdy nie ruszyła.
--
-- Ta tabela zapisuje ZAMIAR wysyłki, w osobnej transakcji zatwierdzonej
-- PRZED żądaniem HTTP. Wiersz bez `zakonczono_ts` oznacza dokładnie
-- jedno: „wyszliśmy do KSeF i nie wiemy, co się stało". Wznowienie
-- takiej faktury nie wysyła jej ponownie — wymaga sprawdzenia stanu po
-- stronie KSeF (`ksef dosylka` / zapytanie o status sesji).
--
-- Dlaczego osobna tabela, a nie nowy status w `faktura_sprzedazy`:
-- `status` ma ograniczenie CHECK, a SQLite nie potrafi go zmienić bez
-- przebudowy całej tabeli razem z kluczami obcymi. Osobna tabela jest
-- tańsza, a przy okazji jest append-only śladem WSZYSTKICH prób, nie
-- tylko ostatniej — przy dochodzeniu, czy doszło do duplikatu, liczy się
-- właśnie historia prób, nie stan końcowy.

CREATE TABLE IF NOT EXISTS proba_wysylki_ksef (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    srodowisko TEXT NOT NULL,
    rozpoczeto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    -- NULL = próba nierozstrzygnięta. Nie wolno na jej podstawie ani
    -- wysłać ponownie, ani uznać faktury za niewysłaną.
    zakonczono_ts TEXT,
    wynik TEXT CHECK (wynik IN ('przyjeta', 'wyslana', 'odrzucona', 'blad')),
    nr_ksef TEXT,
    szczegoly TEXT
);

CREATE INDEX IF NOT EXISTS idx_proba_wysylki_ksef_faktura
    ON proba_wysylki_ksef (faktura_id);
