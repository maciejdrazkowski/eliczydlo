-- Migracja 0203: zawieszenie obejmujące wyłącznie pełny luty może trwać krócej niż 30 dni.
--
-- Art. 23 ust. 3 ustawy Prawo przedsiębiorców: gdy zawieszenie obejmuje wyłącznie pełny
-- miesiąc luty danego roku kalendarzowego, minimalnym okresem jest liczba dni lutego (28
-- albo 29). CHECK z migracji 0185 odrzucał każdy okres krótszy niż 30 dni, więc taki
-- okres nie dawał się zapisać.
--
-- POWÓD przebudowy: SQLite nie zmienia CHECK w istniejącej tabeli. Tabela idzie przez
-- przebudowę jak w 0149: nowa tabela z tymi samymi kolumnami, wartościami `id` i danymi,
-- potem wyzwalacze nakładania i wpis `entity_id` odtworzone na nowo. Licznik AUTOINCREMENT
-- też jest przenoszony, żeby numer usuniętego okresu nie wrócił do innego zawieszenia.
-- Żadna tabela nie ma klucza obcego do `okres_zawieszenia` (sprawdzone w migracjach).

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE okres_zawieszenia_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- `date(x) IS x`: napis, który nie jest datą, dawałby NULL zamiast
    -- odmowy, a `NULL` w porównaniu przechodzi CHECK jako spełniony.
    od TEXT NOT NULL CHECK (date(od) IS od),

    -- NULL = zawieszenie bezterminowe (wniosek bez daty wznowienia).
    -- Minimum 30 dni (art. 23 ust. 1 ustawy Prawo przedsiębiorców), dni liczą się
    -- włącznie, stąd +1. Wyjątek z art. 23 ust. 3: okres od 1 lutego do ostatniego
    -- dnia lutego tego samego roku.
    do TEXT
        CHECK (do IS NULL OR date(do) IS do)
        CHECK (do IS NULL OR do >= od)
        CHECK (do IS NULL OR julianday(do) - julianday(od) + 1 >= 30
            OR (substr(od, 6) = '02-01' AND do = date(od, '+1 month', '-1 day'))),

    -- Skąd wiadomo, że okres jest taki. Wpis bez źródła jest cudzą
    -- pamięcią, nie ustaleniem (jak `podstawa` w `profil_cit`).
    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Licznik idzie przed danymi: wiersze z jawnym `id` podnoszą go tylko do największego
-- numeru, a numery usuniętych ostatnich wierszy mają zostać zajęte.
INSERT INTO sqlite_sequence (name, seq)
SELECT 'okres_zawieszenia_nowa', seq FROM sqlite_sequence WHERE name = 'okres_zawieszenia';

INSERT INTO okres_zawieszenia_nowa (id, od, do, podstawa, utworzono, entity_id)
SELECT id, od, do, podstawa, utworzono, entity_id FROM okres_zawieszenia;

DROP TABLE okres_zawieszenia;
ALTER TABLE okres_zawieszenia_nowa RENAME TO okres_zawieszenia;

-- Dwa okresy zawieszenia nie mogą dzielić dnia: w takim dniu działalność
-- byłaby jednocześnie zawieszona i wykonywana w dwóch wpisach.
CREATE TRIGGER IF NOT EXISTS trg_okres_zawieszenia_nakladanie_insert
BEFORE INSERT ON okres_zawieszenia
WHEN EXISTS (
    SELECT 1 FROM okres_zawieszenia
     WHERE NEW.od <= COALESCE(do, '9999-12-31')
       AND COALESCE(NEW.do, '9999-12-31') >= od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okresy zawieszenia nie mogą się nakładać: dzień wspólny dwóm wierszom oznaczałby zawieszenie podwójne.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_zawieszenia_nakladanie_update
BEFORE UPDATE OF od, do ON okres_zawieszenia
WHEN EXISTS (
    SELECT 1 FROM okres_zawieszenia
     WHERE id <> NEW.id
       AND NEW.od <= COALESCE(do, '9999-12-31')
       AND COALESCE(NEW.do, '9999-12-31') >= od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okresy zawieszenia nie mogą się nakładać: dzień wspólny dwóm wierszom oznaczałby zawieszenie podwójne.');
END;

CREATE TRIGGER IF NOT EXISTS trg_okres_zawieszenia_entity_id
AFTER INSERT ON okres_zawieszenia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE okres_zawieszenia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
