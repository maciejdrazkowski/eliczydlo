-- Migracja 0043 — ewidencja wyposażenia (`wyposazenie dodaj`, `wyposazenie lista`).
--
-- POWÓD: segregator
-- księgowy ma zawierać ewidencję wyposażenia, a program nie miał dla
-- niej żadnego miejsca. Wyposażenie to rzeczowe składniki majątku
-- związane z działalnością, które nie są środkami trwałymi
-- (rozporządzenie w sprawie PKPiR, Dz.U. 2025 poz. 1299, objaśnienie
-- 13 do załącznika, kolumna 15: „wartość zakupionego wyposażenia, to
-- jest rzeczowych składników majątku, związanych z wykonywaną
-- działalnością, niezaliczonych, zgodnie z przepisami ustawy o podatku
-- dochodowym, do środków trwałych"). Sprawdzone w ELI:
-- rozporządzenie wymienia wyposażenie WYŁĄCZNIE w tym objaśnieniu —
-- nie nakłada obowiązku prowadzenia osobnej ewidencji i nie podaje jej
-- wzoru. Zestaw kolumn poniżej pochodzi więc z polecenia właściciela,
-- nie z przepisu.
--
-- KOSZT W KSIĘDZE I EWIDENCJA TO DWIE RZECZY. Wydatek na wyposażenie
-- wchodzi do PKPiR zwykłą ścieżką (zakup, kolumna 15). Ta tabela go nie
-- księguje i nie zmienia żadnego wpisu księgi — jest rejestrem rzeczy,
-- nie zapisem kosztu.
--
-- BEZ WARTOŚCI DOMYŚLNYCH. Data nabycia, data przyjęcia do używania,
-- numer dowodu zakupu, nazwa i cena nabycia są NOT NULL i bez DEFAULT:
-- wpisanie „dzisiejszej daty" albo „pewnie z faktury" byłoby
-- wymyśleniem treści ewidencji (reguła 5 README). Odmowę z komunikatem
-- daje usługa (`uslugi/wyposazenie.py`); CHECK-i poniżej to drugi
-- zamek, gdyby ktoś wstawił wiersz obok usługi.
--
-- LICZBA PORZĄDKOWA (`lp`) to numer pozycji ewidencji, nadawany
-- kolejno przez usługę; UNIQUE nie pozwala jej powtórzyć.
--
-- KWOTA jako TEKST z dwoma miejscami po kropce, jak w `wplata` i
-- `zlozenie` (Decimal w programie, nigdy REAL).
--
-- LIKWIDACJA/ZBYCIE. Data i przyczyna idą parą: albo obie, albo żadna
-- (pozycja nieskreślona). Polecenia, które je ustawia, ta migracja nie
-- wprowadza — kolumny są częścią wzoru ewidencji i czekają na nie.

BEGIN;

CREATE TABLE IF NOT EXISTS wyposazenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Liczba porządkowa = numer pozycji ewidencji.
    lp INTEGER NOT NULL UNIQUE CHECK (lp >= 1),
    -- 'YYYY-MM-DD'. `date(x) IS x` odrzuca zarówno zły format, jak i
    -- datę nieistniejącą (2026-02-30): `date()` zwraca wtedy NULL.
    data_nabycia TEXT NOT NULL CHECK (date(data_nabycia) IS data_nabycia),
    -- Data przyjęcia do używania w działalności. Nie wcześniej niż nabycie.
    data_przyjecia TEXT NOT NULL CHECK (
        date(data_przyjecia) IS data_przyjecia
        AND data_przyjecia >= data_nabycia
    ),
    numer_dowodu_zakupu TEXT NOT NULL CHECK (length(trim(numer_dowodu_zakupu)) > 0),
    nazwa TEXT NOT NULL CHECK (length(trim(nazwa)) > 0),
    -- Cena nabycia albo koszt wytworzenia, dodatnia, 'NNN.NN': cyfry,
    -- dokładnie jedna kropka i dwa miejsca po niej (jak `wyposazenie.model`
    -- zapisuje kwotę). `NOT GLOB '*.*.*'` odrzuca '1.2.34', które samo
    -- `[0-9]*.[0-9][0-9]` przepuszcza.
    cena_nabycia TEXT NOT NULL CHECK (
        cena_nabycia GLOB '[0-9]*.[0-9][0-9]'
        AND cena_nabycia NOT GLOB '*[^0-9.]*'
        AND cena_nabycia NOT GLOB '*.*.*'
        AND CAST(cena_nabycia AS REAL) > 0
    ),
    data_likwidacji TEXT CHECK (
        data_likwidacji IS NULL
        OR (date(data_likwidacji) IS data_likwidacji
            AND data_likwidacji >= data_przyjecia)
    ),
    przyczyna_likwidacji TEXT CHECK (
        przyczyna_likwidacji IS NULL OR length(trim(przyczyna_likwidacji)) > 0
    ),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((data_likwidacji IS NULL) = (przyczyna_likwidacji IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_wyposazenie_entity
    ON wyposazenie (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_wyposazenie_entity_id
AFTER INSERT ON wyposazenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wyposazenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
