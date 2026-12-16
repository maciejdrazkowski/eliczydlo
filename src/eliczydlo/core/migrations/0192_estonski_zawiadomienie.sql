-- Estoński CIT (ryczałt od dochodów spółek): zawiadomienie ZAW-RD o wyborze i oświadczenia
-- warunków wejścia (PIT/CIT: art. 28j ust. 1 pkt 7, art. 28j i 28k ustawy o CIT).
-- Klucz to początek pierwszego roku podatkowego w ryczałcie (`okres_od`), bo od niego zależy
-- termin zawiadomienia. Daty ISO RRRR-MM-DD. Wybór formy zapisuje się w kartotece CIT
-- (`profil_cit`, status `ryczalt`) w tej samej transakcji co zawiadomienie.

BEGIN;

CREATE TABLE IF NOT EXISTS estonski_zawiadomienie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    okres_od TEXT NOT NULL UNIQUE
        CHECK (okres_od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    data_zlozenia TEXT NOT NULL
        CHECK (data_zlozenia GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Stawka 10 % dla małego podatnika i rozpoczynającego, 20 % dla pozostałych (art. 28o ust. 1).
    status_stawki TEXT NOT NULL
        CHECK (status_stawki IN ('maly', 'rozpoczynajacy', 'pozostaly')),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_estonski_zawiadomienie_entity_id
AFTER INSERT ON estonski_zawiadomienie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE estonski_zawiadomienie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Jedna odpowiedź na jeden warunek w jednym roku. Zmiana odpowiedzi to UPDATE, a w dzienniku
-- zostaje poprzednia wartość (`core.dziennik`).
CREATE TABLE IF NOT EXISTS estonski_oswiadczenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    okres_od TEXT NOT NULL
        CHECK (okres_od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    kod TEXT NOT NULL CHECK (kod IN (
        'przychody_pasywne_ponizej_50',
        'zatrudnienie_lub_wydatki',
        'wspolnicy_osoby_fizyczne',
        'brak_udzialow_w_innych_podmiotach',
        'brak_sprawozdan_msr',
        'brak_wylaczen_art_28k'
    )),
    spelnia INTEGER NOT NULL CHECK (spelnia IN (0, 1)),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (okres_od, kod)
);

CREATE TRIGGER IF NOT EXISTS trg_estonski_oswiadczenie_entity_id
AFTER INSERT ON estonski_oswiadczenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE estonski_oswiadczenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
