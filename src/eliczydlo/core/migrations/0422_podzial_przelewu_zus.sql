-- Migracja 0422: przelew na rachunek składkowy ZUS może obejmować kilka rodzajów wpłat.
--
-- Jeden przelew na indywidualny rachunek składkowy obejmuje składki społeczne, zdrowotną, Fundusz Pracy
-- i składki pracowników. Indeks `uq_wplata_wyciag_pozycja` (migracja 0284) pozwalał na jedną wpłatę
-- z pozycji wyciągu, więc taki przelew dawał się zatwierdzić tylko w całości jednym rodzajem.
--
-- 1. Unikalność `wplata.wyciag_pozycja_id` zastępuje unikalność pary (pozycja, rodzaj, okres): jedna pozycja
--    może mieć po jednej wpłacie na rodzaj i okres. Dane sprzed migracji ten warunek spełniają, bo stary indeks
--    już wykluczał więcej niż jedną wpłatę na pozycję. Nic nie jest przepisywane.
-- 2. `bank_propozycja_wplata` trzyma wpłaty należące do decyzji i flagę, czy decyzja je utworzyła. Zastępuje
--    `wplata_id` i `wplata_utworzona` z `bank_propozycja_decyzja`, bo decyzja może mieć kilka wpłat. Dotychczasowe
--    dowiązania przechodzą do tej tabeli.
-- 3. `bank_propozycja_decyzja` traci `wplata_id`, `wplata_utworzona` i `rodzaj_wplaty`: rodzaj i okres każdej
--    wpłaty niesie sama wpłata w `wplata`. Tabela jest odtwarzana, bo SQLite nie usuwa kolumn z CHECK-iem.
--    Wiersze decyzji (w tym odrzucone) i ich `id` zostają.

DROP INDEX IF EXISTS uq_wplata_wyciag_pozycja;

CREATE UNIQUE INDEX IF NOT EXISTS uq_wplata_wyciag_pozycja_rodzaj_okres
    ON wplata (wyciag_pozycja_id, rodzaj, okres)
    WHERE wyciag_pozycja_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS bank_propozycja_wplata (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Klucz na pozycję, nie na decyzję: decyzja odrzucona nie ma wpłat, a odtwarzanie decyzji nie
    -- ciągnie za sobą tej tabeli.
    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),
    wplata_id INTEGER NOT NULL UNIQUE REFERENCES wplata (id),
    -- Prawda, gdy zatwierdzenie utworzyło wpłatę; fałsz, gdy dowiązało wpłatę wpisaną wcześniej ręcznie.
    -- Od tego zależy, czy cofnięcie usunie wpłatę, czy tylko ją odepnie od pozycji.
    wplata_utworzona INTEGER NOT NULL DEFAULT 0 CHECK (wplata_utworzona IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_bank_propozycja_wplata_pozycja
    ON bank_propozycja_wplata (pozycja_id);

CREATE TRIGGER IF NOT EXISTS trg_bank_propozycja_wplata_entity_id
AFTER INSERT ON bank_propozycja_wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE bank_propozycja_wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

INSERT INTO bank_propozycja_wplata (pozycja_id, wplata_id, wplata_utworzona, entity_id)
SELECT pozycja_id, wplata_id, wplata_utworzona, entity_id
  FROM bank_propozycja_decyzja
 WHERE wplata_id IS NOT NULL;

CREATE TABLE bank_propozycja_decyzja_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),

    decyzja TEXT NOT NULL CHECK (decyzja IN ('zatwierdzona', 'odrzucona')),
    rodzaj TEXT CHECK (rodzaj IN ('podatek', 'zus', 'prowizja')),
    okres TEXT,                            -- 'RRRR-MM' po ewentualnej korekcie użytkownika
    data_wplaty TEXT,                      -- 'YYYY-MM-DD' po ewentualnej korekcie
    rozstrzygnieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO bank_propozycja_decyzja_nowa (
    id, pozycja_id, decyzja, rodzaj, okres, data_wplaty, rozstrzygnieto_ts, entity_id
)
SELECT id, pozycja_id, decyzja, rodzaj, okres, data_wplaty, rozstrzygnieto_ts, entity_id
  FROM bank_propozycja_decyzja;

DROP TABLE bank_propozycja_decyzja;

ALTER TABLE bank_propozycja_decyzja_nowa RENAME TO bank_propozycja_decyzja;

CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_propozycja_decyzja_pozycja
    ON bank_propozycja_decyzja (pozycja_id);

CREATE TRIGGER IF NOT EXISTS trg_bank_propozycja_decyzja_entity_id
AFTER INSERT ON bank_propozycja_decyzja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE bank_propozycja_decyzja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
