-- Sprawy sytuacji podatkowych: odpowiedzi użytkownika na pytania karty, decyzja o wyjściu i dowody, na których
-- decyzja się opiera. Odpowiedzi i decyzji nie da się odtworzyć z bazy, więc kształt tabel jest pełny od razu:
-- zmiana po wydaniu wymaga kolejnej migracji. Tabele zostają puste, dopóki kod sytuacji ich nie używa.
--
-- Zapis jest tylko dopisywany. Nowa odpowiedź to nowy wiersz, nowa decyzja wskazuje poprzednią przez `poprzednia_id`,
-- a wyzwalacze odrzucają zmianę i usunięcie tak jak w 0414. Wyjątek to uzupełnienie pustego `entity_id`.
-- Pierwsza decyzja w sprawie (bez `poprzednia_id`) jest jedna na kartę i klucz.

CREATE TABLE sytuacja_odpowiedz (
    id INTEGER PRIMARY KEY,
    karta TEXT NOT NULL,
    klucz TEXT NOT NULL,
    fakt TEXT NOT NULL,
    wartosc TEXT NOT NULL,
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX sytuacja_odpowiedz_karta_klucz ON sytuacja_odpowiedz (karta, klucz, fakt, id);

CREATE TABLE sytuacja_decyzja (
    id INTEGER PRIMARY KEY,
    karta TEXT NOT NULL,
    klucz TEXT NOT NULL,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wybrane', 'odlozone', 'nie_dotyczy', 'zakonczone')),
    -- Wybrane wyjście musi być opisane, inaczej decyzja nie mówi, co użytkownik przyjął.
    wyjscie TEXT CHECK (rodzaj <> 'wybrane' OR (wyjscie IS NOT NULL AND TRIM(wyjscie) <> '')),
    -- `IS`, nie `=`: dla daty spoza kalendarza date() daje NULL, a CHECK z wynikiem NULL przepuszcza wiersz.
    przypomnij_od TEXT CHECK (date(przypomnij_od) IS przypomnij_od),
    uzasadnienie TEXT NOT NULL DEFAULT '',
    -- Kod stanu karty (12 znaków), na którym decyzja została podjęta.
    kod_stanu TEXT NOT NULL CHECK (length(kod_stanu) = 12),
    obraz TEXT NOT NULL CHECK (json_valid(obraz)),
    poprzednia_id INTEGER UNIQUE REFERENCES sytuacja_decyzja(id),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (rodzaj <> 'odlozone' OR przypomnij_od IS NOT NULL)
);

CREATE UNIQUE INDEX sytuacja_decyzja_pierwsza ON sytuacja_decyzja (karta, klucz) WHERE poprzednia_id IS NULL;

CREATE TABLE sytuacja_dowod (
    id INTEGER PRIMARY KEY,
    decyzja_id INTEGER NOT NULL REFERENCES sytuacja_decyzja (id),
    dowod TEXT NOT NULL,
    dokument_id INTEGER REFERENCES dokument (id),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (decyzja_id, dowod, dokument_id)
);

CREATE TRIGGER trg_sytuacja_odpowiedz_entity_id
AFTER INSERT ON sytuacja_odpowiedz
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sytuacja_odpowiedz
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_sytuacja_odpowiedz_bez_zmian
BEFORE UPDATE ON sytuacja_odpowiedz
WHEN NOT (
    OLD.entity_id = ''
    AND NEW.entity_id <> ''
    AND NEW.id IS OLD.id
    AND NEW.karta IS OLD.karta
    AND NEW.klucz IS OLD.klucz
    AND NEW.fakt IS OLD.fakt
    AND NEW.wartosc IS OLD.wartosc
    AND NEW.zapisano_ts IS OLD.zapisano_ts
)
BEGIN
    SELECT RAISE(ABORT, 'Odpowiedzi i decyzji w sprawie nie zmienia się: nowa odpowiedź to nowy wiersz.');
END;

CREATE TRIGGER trg_sytuacja_odpowiedz_bez_usuwania
BEFORE DELETE ON sytuacja_odpowiedz
BEGIN
    SELECT RAISE(ABORT, 'Odpowiedzi i decyzji w sprawie nie usuwa się: zostają jako ślad.');
END;

CREATE TRIGGER trg_sytuacja_decyzja_entity_id
AFTER INSERT ON sytuacja_decyzja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sytuacja_decyzja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_sytuacja_decyzja_bez_zmian
BEFORE UPDATE ON sytuacja_decyzja
WHEN NOT (
    OLD.entity_id = ''
    AND NEW.entity_id <> ''
    AND NEW.id IS OLD.id
    AND NEW.karta IS OLD.karta
    AND NEW.klucz IS OLD.klucz
    AND NEW.rodzaj IS OLD.rodzaj
    AND NEW.wyjscie IS OLD.wyjscie
    AND NEW.przypomnij_od IS OLD.przypomnij_od
    AND NEW.uzasadnienie IS OLD.uzasadnienie
    AND NEW.kod_stanu IS OLD.kod_stanu
    AND NEW.obraz IS OLD.obraz
    AND NEW.poprzednia_id IS OLD.poprzednia_id
    AND NEW.zapisano_ts IS OLD.zapisano_ts
)
BEGIN
    SELECT RAISE(ABORT, 'Odpowiedzi i decyzji w sprawie nie zmienia się: nowa odpowiedź to nowy wiersz.');
END;

CREATE TRIGGER trg_sytuacja_decyzja_bez_usuwania
BEFORE DELETE ON sytuacja_decyzja
BEGIN
    SELECT RAISE(ABORT, 'Odpowiedzi i decyzji w sprawie nie usuwa się: zostają jako ślad.');
END;

CREATE TRIGGER trg_sytuacja_dowod_entity_id
AFTER INSERT ON sytuacja_dowod
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sytuacja_dowod
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_sytuacja_dowod_bez_zmian
BEFORE UPDATE ON sytuacja_dowod
WHEN NOT (
    OLD.entity_id = ''
    AND NEW.entity_id <> ''
    AND NEW.id IS OLD.id
    AND NEW.decyzja_id IS OLD.decyzja_id
    AND NEW.dowod IS OLD.dowod
    AND NEW.dokument_id IS OLD.dokument_id
    AND NEW.zapisano_ts IS OLD.zapisano_ts
)
BEGIN
    SELECT RAISE(ABORT, 'Odpowiedzi i decyzji w sprawie nie zmienia się: nowa odpowiedź to nowy wiersz.');
END;

CREATE TRIGGER trg_sytuacja_dowod_bez_usuwania
BEFORE DELETE ON sytuacja_dowod
BEGIN
    SELECT RAISE(ABORT, 'Odpowiedzi i decyzji w sprawie nie usuwa się: zostają jako ślad.');
END;
