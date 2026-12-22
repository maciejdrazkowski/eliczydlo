-- Stawka ryczałtu od dochodów spółek (art. 28o ust. 1 ustawy o CIT) potwierdzana osobno dla
-- każdego roku podatkowego.
--
-- POWÓD. Status „mały”, „rozpoczynający” albo „pozostały” zapisany raz w ZAW-RD obowiązywał we
-- wszystkich latach ryczałtu. Przepis wiąże stawkę z rokiem: mały podatnik to przychód „w poprzednim
-- roku podatkowym” (art. 4a pkt 10), a „rozpoczynający” to tylko pierwszy rok działalności. Każdy rok
-- dostaje więc swój wiersz. Brak wiersza za rok to odmowa, nie wartość domyślna.
--
-- Status z ZAW-RD przechodzi do roku, w którym zaczyna się ryczałt (ta sama wartość, co była w ZAW-RD).
-- Dwa zawiadomienia w jednym roku z tym samym statusem dają jeden wiersz, a z różnymi żadnego: program nie
-- zgaduje, który obowiązywał, i pyta o status roku. Oba statusy zostają w dzienniku zdarzeń.
-- Kolumna `status_stawki` w `estonski_zawiadomienie` znika: jedyne źródło stawki to ta tabela.
-- Istniejących migracji nie zmieniamy.

BEGIN;

CREATE TABLE IF NOT EXISTS estonski_status_roku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rok INTEGER NOT NULL UNIQUE CHECK (rok BETWEEN 2000 AND 2999),
    -- Stawka 10 % dla małego podatnika i rozpoczynającego, 20 % dla pozostałych (art. 28o ust. 1).
    status_stawki TEXT NOT NULL
        CHECK (status_stawki IN ('maly', 'rozpoczynajacy', 'pozostaly')),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_estonski_status_roku_entity_id
AFTER INSERT ON estonski_status_roku
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE estonski_status_roku
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

INSERT INTO estonski_status_roku (rok, status_stawki)
SELECT CAST(substr(okres_od, 1, 4) AS INTEGER), MIN(status_stawki)
  FROM estonski_zawiadomienie
 GROUP BY CAST(substr(okres_od, 1, 4) AS INTEGER)
HAVING COUNT(DISTINCT status_stawki) = 1;

ALTER TABLE estonski_zawiadomienie DROP COLUMN status_stawki;

COMMIT;
