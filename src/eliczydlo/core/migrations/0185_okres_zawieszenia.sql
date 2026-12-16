-- Zawieszenie wykonywania działalności gospodarczej wpisane do CEIDG
-- (ustawa Prawo przedsiębiorców, art. 22-25). Wzorzec jak `profil_cit`
-- (migracja 0037) i `polityka_rachunkowosci` (0036): para wyzwalaczy
-- nakładania z `COALESCE(do, '9999-12-31')`, brak wartości domyślnych.

CREATE TABLE IF NOT EXISTS okres_zawieszenia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- `date(x) IS x`: napis, który nie jest datą, dawałby NULL zamiast
    -- odmowy, a `NULL` w porównaniu przechodzi CHECK jako spełniony.
    od TEXT NOT NULL CHECK (date(od) IS od),

    -- NULL = zawieszenie bezterminowe (wniosek bez daty wznowienia).
    -- Minimalny okres zawieszenia z CEIDG: 30 dni (art. 23 ust. 1
    -- ustawy Prawo przedsiębiorców). Dni liczą się włącznie, stąd +1.
    do TEXT
        CHECK (do IS NULL OR date(do) IS do)
        CHECK (do IS NULL OR do >= od)
        CHECK (do IS NULL OR julianday(do) - julianday(od) + 1 >= 30),

    -- Skąd wiadomo, że okres jest taki. Wpis bez źródła jest cudzą
    -- pamięcią, nie ustaleniem (jak `podstawa` w `profil_cit`).
    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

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
