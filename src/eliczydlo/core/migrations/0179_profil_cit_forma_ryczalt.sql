-- Migracja 0179: forma „ryczalt” (estoński CIT, ryczałt od dochodów spółek) w kartotece CIT.
-- Program tej formy nie liczy: stawka_cit odmawia CIT klasycznego i jego zaliczek (kod
-- podatki.cit_forma_ryczalt). Bez wartości w CHECK człowiek nie mógłby zapisać faktu, który
-- wyłącza liczenie, a odmowa byłaby zgadywaniem z braku wiersza.
--
-- SQLite nie zmienia CHECK w miejscu, więc tabela jest przebudowana: te same kolumny, te same
-- dane (identyfikatory i czasy zostają), te same wyzwalacze nakładania i jedna otwarta kartoteka.

BEGIN;

DROP TRIGGER IF EXISTS trg_profil_cit_nakladanie_insert;
DROP TRIGGER IF EXISTS trg_profil_cit_nakladanie_update;
DROP TRIGGER IF EXISTS trg_profil_cit_entity_id;
DROP INDEX IF EXISTS uq_profil_cit_otwarty;

CREATE TABLE profil_cit_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    status_podatnika TEXT NOT NULL
        CHECK (status_podatnika IN ('maly', 'rozpoczynajacy', 'pozostaly', 'ryczalt')),

    czestotliwosc_zaliczek TEXT NOT NULL
        CHECK (czestotliwosc_zaliczek IN ('miesieczna', 'kwartalna')),

    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO profil_cit_nowa (
    id, obowiazuje_od, obowiazuje_do, status_podatnika,
    czestotliwosc_zaliczek, podstawa, utworzono, entity_id
)
SELECT
    id, obowiazuje_od, obowiazuje_do, status_podatnika,
    czestotliwosc_zaliczek, podstawa, utworzono, entity_id
  FROM profil_cit;

-- Licznik AUTOINCREMENT idzie za tabelą: id usuniętej kartoteki nie wraca po przebudowie.
UPDATE sqlite_sequence
   SET seq = (SELECT seq FROM sqlite_sequence WHERE name = 'profil_cit')
 WHERE name = 'profil_cit_nowa'
   AND (SELECT seq FROM sqlite_sequence WHERE name = 'profil_cit') > seq;

DROP TABLE profil_cit;
ALTER TABLE profil_cit_nowa RENAME TO profil_cit;

CREATE UNIQUE INDEX IF NOT EXISTS uq_profil_cit_otwarty
    ON profil_cit (obowiazuje_do)
    WHERE obowiazuje_do IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_profil_cit_nakladanie_insert
BEFORE INSERT ON profil_cit
WHEN EXISTS (
    SELECT 1 FROM profil_cit
     WHERE NEW.obowiazuje_od <= COALESCE(obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Kartoteki CIT nie mogą się nakładać — dzień wspólny dwóm wierszom miałby dwie stawki naraz.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_cit_nakladanie_update
BEFORE UPDATE OF obowiazuje_od, obowiazuje_do ON profil_cit
WHEN EXISTS (
    SELECT 1 FROM profil_cit
     WHERE id <> NEW.id
       AND NEW.obowiazuje_od <= COALESCE(obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Kartoteki CIT nie mogą się nakładać — dzień wspólny dwóm wierszom miałby dwie stawki naraz.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_cit_entity_id
AFTER INSERT ON profil_cit
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE profil_cit
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
