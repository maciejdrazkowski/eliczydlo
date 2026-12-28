-- Odpowiedź o metodzie kasowej (art. 14c PIT) dla jednego wpisu KPiR w okresie zawieszenia.
-- Dotyczy korekty albo faktury zaliczkowej: seria inna niż FV nie mówi, czy sprzedaż jest z metody
-- kasowej i w jakim terminie, więc odpowiedź człowieka rozstrzyga, czy przychód zostaje w podstawie
-- składki (art. 81 ust. 2zd pkt 1 ustawy o świadczeniach opieki zdrowotnej). Brak wiersza znaczy brak
-- odpowiedzi, nie „nie”.
CREATE TABLE IF NOT EXISTS zawieszenie_wpis_kasowy (
    kpir_wpis_id INTEGER NOT NULL UNIQUE,
    kasowy INTEGER NOT NULL CHECK (kasowy IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_zawieszenie_wpis_kasowy_entity_id
AFTER INSERT ON zawieszenie_wpis_kasowy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zawieszenie_wpis_kasowy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
