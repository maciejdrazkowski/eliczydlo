-- Kolejka zadań sieciowych.
--
-- Proces strony nie ma sieci. Operację, która łączy się z KSeF,
-- bramką JPK, białą listą albo Dyskiem Google, strona tylko ZLECA
-- wierszem w tej tabeli, a wykonuje ją osobny proces workera tym samym
-- adapterem, którego używa wiersz poleceń.
--
-- `token_operacji` UNIQUE: formularz niesie jednorazowy token, więc drugi
-- POST z tym samym tokenem nie tworzy drugiego zadania, tylko dostaje
-- pierwsze. Zapis i odczyt wyłącznie przez `uslugi/kolejka.py`.
--
-- `rodzaj` nie ma CHECK w bazie: zamknięta lista mieszka w
-- `uslugi.kolejka.RODZAJE` i jej zupełność pilnuje test. CHECK tutaj
-- wymagałby nowej migracji przy każdym nowym rodzaju, a baza nowsza niż
-- program i tak jest odmową (`zapewnij_baze_nie_wyprzedzila_programu`).

CREATE TABLE IF NOT EXISTS kolejka_zadan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_operacji TEXT NOT NULL UNIQUE CHECK (length(token_operacji) >= 16),
    rodzaj TEXT NOT NULL CHECK (length(rodzaj) > 0),
    parametry TEXT NOT NULL CHECK (json_valid(parametry)),
    stan TEXT NOT NULL DEFAULT 'oczekuje'
        CHECK (stan IN ('oczekuje', 'w_toku', 'zakonczone', 'blad')),
    wynik TEXT CHECK (wynik IS NULL OR json_valid(wynik)),
    zlecono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    rozpoczeto_ts TEXT,
    zakonczono_ts TEXT,
    command_id TEXT,
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_kolejka_zadan_stan
    ON kolejka_zadan (stan, id);

CREATE TRIGGER IF NOT EXISTS trg_kolejka_zadan_entity_id
AFTER INSERT ON kolejka_zadan
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kolejka_zadan
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
