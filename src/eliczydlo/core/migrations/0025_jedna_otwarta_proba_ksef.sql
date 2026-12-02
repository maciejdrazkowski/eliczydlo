-- Migracja 0025: najwyżej JEDNA otwarta próba wysyłki do KSeF na fakturę.
--
-- Migracja 0014 dała tabelę `proba_wysylki_ksef`, w której wiersz bez
-- `zakonczono_ts` znaczy „wyszliśmy do KSeF i nie wiemy, co się stało".
-- `ksef.proba.odmow_gdy_otwarta` sprawdza przed każdą wysyłką, czy taki
-- wiersz już jest — i odmawia, żeby nie zrobić duplikatu w rejestrze
-- krajowym.
--
-- SPRAWDZENIE NIE WYSTARCZAŁO, bo leżało w INNEJ transakcji niż zapis.
--
-- Obie ścieżki wysyłkowe mają między jednym a drugim całą robotę, która
-- musi się zdarzyć POZA transakcją: `faktury.wystaw` buduje w tym oknie
-- XML i waliduje go wobec XSD, `ksef.dosylka` uwierzytelnia się w KSeF.
-- Dwóch pisarzy — okno GUI i zadanie Harmonogramu Windows, albo dwa
-- terminale — przechodziło więc sprawdzenie jednocześnie i każdy
-- dopisywał własny wiersz. Klasyczne TOCTOU. Zmierzone dwoma wątkami na
-- osobnych połączeniach do jednego pliku bazy (`tests/
-- test_ksef_proba_wyscig.py`): przed tą migracją obie ścieżki kończyły
-- się DWIEMA otwartymi próbami na jedną fakturę.
--
-- Dwie otwarte próby to stan, w którym program nie wie, ile razy faktura
-- poszła do KSeF, a rozstrzyganie dostaje dwa wiersze na jedno zdarzenie.
--
-- DLACZEGO WIĘZ W SCHEMACIE, A NIE OBRONA W KODZIE.
--
-- Rozważone i odrzucone:
--
-- 1. Objąć sprawdzenie i zapis JEDNĄ transakcją. Wystarczyłoby
--    (`BEGIN IMMEDIATE` bierze blokadę pisarza od razu), ale w
--    `faktury.wystaw` ta transakcja musiałaby objąć budowę XML i
--    walidację XSD, a w `ksef.dosylka` rundę HTTP do uwierzytelnienia.
--    Trzymanie blokady pisarza przez runde sieciową zablokowałoby GUI na
--    czas timeoutu KSeF — lekarstwo gorsze od choroby, a przy okazji
--    złamanie zasady z `core/transakcja.py` („nie wołaj wysyłki w środku
--    bloku").
-- 2. Blokada w kodzie aplikacji (muteks, plik-zamek). Broni tylko przed
--    wątkami JEDNEGO procesu. Tutaj pisarze są w RÓŻNYCH procesach —
--    właśnie taki układ, GUI plus zadanie Harmonogramu, wymusił
--    `busy_timeout` w `core/db.py`. Muteks by tego nie tknął.
-- 3. Ten więz. Odmawia niezależnie od tego, jaki kod woła INSERT — także
--    kod dopisany za rok, także ręczny SQL. Sprawdzenie w kodzie zostaje
--    (daje czytelny komunikat, zanim cokolwiek ruszy), ale to baza jest
--    ostatnim słowem.
--
-- Indeks jest CZĘŚCIOWY (`WHERE zakonczono_ts IS NULL`), bo żaden zwykły
-- UNIQUE nie robi tego, co trzeba:
--
--   * `UNIQUE (faktura_id)` zabroniłby fakturze mieć więcej niż jedną
--     próbę w ogóle. A tabela jest append-only śladem WSZYSTKICH prób
--     (migracja 0014) — po odrzuceniu przez KSeF albo po błędzie sieci
--     faktura ma prawo pójść ponownie i zostawić drugi wiersz.
--   * `UNIQUE (faktura_id, zakonczono_ts)` byłby gorszy niż nic: w
--     SQLite dwa NULL-e w UNIQUE NIE kolidują ze sobą, więc dwie OTWARTE
--     próby przeszłyby przez taki więz bez oporu — czyli dokładnie ten
--     przypadek, o który tu chodzi.
--
-- Warunek zawęża unikalność do wierszy nierozstrzygniętych i tylko do
-- nich: zamknięte próby indeks w ogóle pomija.
--
-- CO SIĘ DZIEJE, GDY W BAZIE JUŻ SIEDZĄ DWIE OTWARTE PRÓBY.
--
-- Migracja ODMAWIA, z komunikatem mówiącym, co zrobić. Nie kasuje
-- żadnego wiersza i nie zamyka żadnej próby po cichu: obie są śladem
-- realnego wyjścia do KSeF, a to, która z nich odpowiada fakturze
-- faktycznie przyjętej, wie wyłącznie KSeF. Zgadywanie tutaj mogłoby
-- skasować jedyny ślad po duplikacie w rejestrze krajowym. Właściciel
-- najpierw rozstrzyga próby (`ksef rozstrzygnij`), potem migracja
-- przechodzi — a `ksef.rozstrzygnij` radzi sobie z dwiema otwartymi
-- próbami z założenia i ta migracja niczego mu nie zabiera.
--
-- Straż jest w SQL, a nie w Pythonie, bo `core/db.py` stosuje migracje
-- przez `executescript` i nie ma miejsca na warunek. Temp-tabela z
-- wyzwalaczem `RAISE(ABORT, ...)` to jedyny sposób, żeby z poziomu SQL
-- podnieść błąd z WŁASNĄ treścią. Obiekty są tymczasowe (`TEMP`), więc
-- w pliku bazy nie zostaje po nich nic — także wtedy, gdy migracja
-- padnie. Powtórne uruchomienie jest bezpieczne (`IF NOT EXISTS`).

CREATE TEMP TABLE IF NOT EXISTS _migracja_0025_straz (faktura_id INTEGER);

CREATE TEMP TRIGGER IF NOT EXISTS _migracja_0025_odmowa
BEFORE INSERT ON _migracja_0025_straz
BEGIN
    SELECT RAISE(ABORT,
        'Migracja 0025 nie może przejść: w bazie jest faktura z DWIEMA (lub więcej) nierozstrzygniętymi próbami wysyłki do KSeF.
Migracja zakłada, że taki stan nie istnieje, i od tej pory baza go nie dopuści — ale istniejących prób NIE KASUJE, bo każda jest śladem realnego wyjścia do KSeF i tylko KSeF wie, która faktura u niego jest.
CO ZROBIĆ: wypisz otwarte próby i rozstrzygnij każdą, po czym uruchom migrację ponownie:
    python -m eliczydlo ksef proby
    python -m eliczydlo ksef rozstrzygnij --proba NUMER_PROBY
Gdy KSeF nie odpowiada, zostaje `ksef rozstrzygnij-recznie` (patrz komunikat wypisywany przez `ksef proby`).');
END;

INSERT INTO _migracja_0025_straz (faktura_id)
SELECT faktura_id
  FROM proba_wysylki_ksef
 WHERE zakonczono_ts IS NULL
 GROUP BY faktura_id
HAVING COUNT(*) > 1;

DROP TRIGGER _migracja_0025_odmowa;
DROP TABLE _migracja_0025_straz;

CREATE UNIQUE INDEX IF NOT EXISTS uq_proba_wysylki_ksef_otwarta
    ON proba_wysylki_ksef (faktura_id)
    WHERE zakonczono_ts IS NULL;
