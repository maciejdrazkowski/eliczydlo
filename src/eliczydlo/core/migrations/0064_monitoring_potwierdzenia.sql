-- Migracja 0064: potwierdzenia przeglądu pozycji kalendarza publikacji.
--
-- Kalendarz roczny publikacji (`uslugi.monitoring`) co wywołanie liczy
-- braki od nowa: pozycja skrzynki pracy istnieje dopóty, dopóki rejestr
-- reguł nie zna wartości na dany rok i nikt jej nie przejrzał. Potwierdzenie
-- przeglądu jest FAKTEM o przeglądzie jednej pozycji (np. „sprawdziłem,
-- że rozporządzenia o minimalnym wynagrodzeniu na 2027 nie ma, bo się
-- opóźnia"), nie logiem: wiersz na identyfikator pozycji jest jeden,
-- UNIQUE domyka duplikaty; drugie potwierdzenie tej samej pozycji
-- odmawia, bo pozycja już nie jest w skrzynce.
-- Pełną historię niesie `dziennik_zdarzen`, jak przy
-- `rozstrzygniecie_duplikatu` (migracja 0030).
--
-- Identyfikator ma kształt pozycji skrzynki (`monitoring:<publikacja>:<rok>`),
-- więc rok następny dostaje swój wiersz: potwierdzenie nie może uciszyć
-- braku roku kolejnego. Sieci tu nie ma: potwierdzenie mówi „człowiek
-- przejrzał", a rejestr reguł sam domyka kalendarz, gdy dostanie regułę.

BEGIN;

CREATE TABLE monitoring_potwierdzenia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Kształt `monitoring:<publikacja>:<rok_graniczny>`, zgodny z
    -- identyfikatorem pozycji skrzynki pracy.
    identyfikator TEXT NOT NULL CHECK (identyfikator <> ''),

    potwierdzone_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (identyfikator)
);

CREATE TRIGGER trg_monitoring_potwierdzenia_entity_id
AFTER INSERT ON monitoring_potwierdzenia
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE monitoring_potwierdzenia
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
