-- Odpowiedź człowieka, czy kontrahent jest podmiotem powiązanym (art. 23m ust. 1 pkt 4
-- ustawy o PIT). Art. 14c ust. 5 pkt 1 PIT wyłącza metodę kasową z transakcji z takim
-- podmiotem, a program tego nie wie. Klucz to kod kraju i identyfikator jak w kol. 5 KPiR
-- („PL” + NIP), więc jedna odpowiedź obowiązuje wszystkie przychody tego kontrahenta.
-- Brak wiersza znaczy brak odpowiedzi, nie „nie”.
CREATE TABLE IF NOT EXISTS kontrahent_powiazany (
    identyfikator TEXT PRIMARY KEY CHECK (length(identyfikator) > 2),
    podmiot_powiazany INTEGER NOT NULL CHECK (podmiot_powiazany IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_kontrahent_powiazany_entity_id
AFTER INSERT ON kontrahent_powiazany
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE kontrahent_powiazany
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
