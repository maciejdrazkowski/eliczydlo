-- Znacznik niepełnosprawności pracownika w kartotece. Osoba z orzeczeniem wchodzi do
-- wskaźnika zatrudnienia osób niepełnosprawnych (art. 21 ust. 1 ustawy o rehabilitacji)
-- za miesiące, które przypadają w oknie [od, do]. Podstawa to orzeczenie albo decyzja,
-- z których wynika stopień: bez niej znacznik nie wchodzi do wyliczenia.
--
-- Stopień to wartość z orzeczenia, nie wynik programu. Osobny od `ubezpieczony.stopien_niepelnosprawnosci`,
-- który wpisuje kod tytułu DRA/RCA (zał. nr 24 cz. I pkt 3): tamto pole nie mówi, od kiedy i do kiedy
-- osoba jest niepełnosprawna, a PFRON tego wymaga.
CREATE TABLE IF NOT EXISTS znacznik_niepelnosprawnosci (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),
    stopien TEXT NOT NULL CHECK (stopien IN ('lekki', 'umiarkowany', 'znaczny')),
    -- Pierwszy dzień okna, RRRR-MM-DD. NULL nie występuje: okno zawsze ma początek.
    od TEXT NOT NULL
        CHECK (od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
        CHECK (date(od) IS od),
    -- Ostatni dzień okna włącznie. NULL = orzeczenie bez terminu.
    do TEXT
        CHECK (do IS NULL OR do GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
        CHECK (do IS NULL OR (date(do) IS do AND do >= od)),
    podstawa TEXT NOT NULL CHECK (length(trim(podstawa)) > 0),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_znacznik_niepelnosprawnosci_osoba
    ON znacznik_niepelnosprawnosci (ubezpieczony_id, od);

-- Jedna osoba ma w danym dniu najwyżej jeden znacznik: dwa okna stopnia naraz nie dają
-- wskaźnikowi jednej odpowiedzi.
CREATE TRIGGER IF NOT EXISTS trg_znacznik_nakladanie_insert
BEFORE INSERT ON znacznik_niepelnosprawnosci
WHEN EXISTS (
    SELECT 1 FROM znacznik_niepelnosprawnosci AS z
     WHERE z.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.od <= COALESCE(z.do, '9999-12-31')
       AND COALESCE(NEW.do, '9999-12-31') >= z.od
)
BEGIN
    SELECT RAISE(ABORT,
        'Znacznik niepełnosprawności nachodzi na inny znacznik tej osoby. Zamknij poprzedni datą wcześniejszą niż nowy.');
END;

CREATE TRIGGER IF NOT EXISTS trg_znacznik_nakladanie_update
BEFORE UPDATE OF ubezpieczony_id, od, do ON znacznik_niepelnosprawnosci
WHEN EXISTS (
    SELECT 1 FROM znacznik_niepelnosprawnosci AS z
     WHERE z.id <> NEW.id
       AND z.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.od <= COALESCE(z.do, '9999-12-31')
       AND COALESCE(NEW.do, '9999-12-31') >= z.od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony znacznik niepełnosprawności nachodzi na inny znacznik tej osoby.');
END;

CREATE TRIGGER IF NOT EXISTS trg_znacznik_entity_id
AFTER INSERT ON znacznik_niepelnosprawnosci
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE znacznik_niepelnosprawnosci
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wybór Funduszu Świadczeń Socjalnych przez pracodawcę, który nie ma go z mocy prawa
-- (poniżej 50 etatów na 1 stycznia, art. 3 ust. 1 ustawy o ZFŚS). Jeden wiersz na podmiot:
-- brak wiersza i `dobrowolny = 0` znaczą to samo, czyli brak funduszu bez obowiązku.
CREATE TABLE IF NOT EXISTS zfss_fundusz (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    dobrowolny INTEGER NOT NULL DEFAULT 0 CHECK (dobrowolny IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_zfss_fundusz_entity_id
AFTER INSERT ON zfss_fundusz
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zfss_fundusz
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
