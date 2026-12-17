-- Migracja 0236: zasiłek macierzyński według art. 31 ust. 3f-4a ustawy zasiłkowej i znacznik FEP.
-- Wiersze zasiłku ZUS RSA dostają pola, z których liczy się 70 % za część urlopu drugiego rodzica (ust. 3f),
-- 70 % przy niewykorzystaniu dnia urlopu rodzicielskiego w pierwszym roku (ust. 3g), wyrównanie do 100 % (ust. 4)
-- i zmniejszenie przy łączeniu z pracą (ust. 4a). Stare wiersze mają NULL: były liczone bez tych przepisów.
-- Składka na FEP (art. 36 ust. 1 ustawy o emeryturach pomostowych) ma znacznik w kartotece osoby i kwotę
-- w pozycji listy płac. Stare pozycje mają 0,00, bo nie było znacznika.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN dni_czesci_drugiego_rodzica INTEGER
    CHECK (dni_czesci_drugiego_rodzica IS NULL OR dni_czesci_drugiego_rodzica >= 0);

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN wymiar_pracy TEXT
    CHECK (wymiar_pracy IS NULL OR (wymiar_pracy <> '' AND CAST(wymiar_pracy AS REAL) >= 0));

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN nie_wykorzystano_urlopu_rodzicielskiego INTEGER
    CHECK (nie_wykorzystano_urlopu_rodzicielskiego IS NULL OR nie_wykorzystano_urlopu_rodzicielskiego IN (0, 1));

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN wyrownanie_do_100 INTEGER
    CHECK (wyrownanie_do_100 IS NULL OR wyrownanie_do_100 IN (0, 1));

ALTER TABLE pozycja_listy_plac ADD COLUMN fep TEXT NOT NULL DEFAULT '0.00';

CREATE TABLE ubezpieczony_fep (
    ubezpieczony_id INTEGER PRIMARY KEY REFERENCES ubezpieczony (id),
    -- Składka liczy się za cały miesiąc, w którym znacznik się zaczyna (art. 37 ust. 1: co miesiąc).
    od_dnia TEXT NOT NULL CHECK (od_dnia GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Tekst z podstawą wpisu (kto i na jakiej podstawie uznał pracę za szczególną); program go nie czyta.
    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),
    -- Znacznik podmiotu jak w migracji 0016.
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_ubezpieczony_fep_entity_id
AFTER INSERT ON ubezpieczony_fep
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ubezpieczony_fep
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
