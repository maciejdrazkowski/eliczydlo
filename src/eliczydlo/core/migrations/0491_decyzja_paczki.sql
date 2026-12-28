BEGIN;

-- Decyzje użytkownika przy paczce miesiąca: odpowiedź na pytanie programu, którą człowiek zapisał, i jej powód.
-- Odpowiedzi nie da się odtworzyć z bazy, więc tabela ma pełny kształt od razu. Pusta tabela nikomu nie przeszkadza.
--
-- `klucz` wskazuje pozycję, której pytanie dotyczy. Tylko jedna decyzja jest `czynna` dla klucza; nowa zastępuje
-- poprzednią przez zmianę jej stanu na `zastapiona`, a wiersz zostaje jako ślad. `odcisk_danych` pilnuje, czy
-- odpowiedź dotyczy jeszcze tych samych danych. `operacja` i `argumenty` to zapamiętana akcja: obie albo obie puste.

CREATE TABLE decyzja_paczki (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    klucz TEXT NOT NULL CHECK (TRIM(klucz) <> ''),
    odcisk_danych TEXT NOT NULL,
    powod TEXT NOT NULL,
    uwaga TEXT NOT NULL DEFAULT '',
    operacja TEXT NULL,
    argumenty TEXT NULL CHECK (argumenty IS NULL OR json_valid(argumenty)),
    zapamietaj INTEGER NOT NULL DEFAULT 0 CHECK (zapamietaj IN (0, 1)),
    stan TEXT NOT NULL DEFAULT 'czynna' CHECK (stan IN ('czynna', 'wykonana', 'wycofana', 'zastapiona')),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zamknieto_ts TEXT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((operacja IS NULL) = (argumenty IS NULL))
);

CREATE UNIQUE INDEX decyzja_paczki_czynna_klucz ON decyzja_paczki (klucz) WHERE stan = 'czynna';

-- Ten sam wzorzec znacznika podmiotu co w migracji 0061 (wyzwalacz, nie DEFAULT, bo wartość jest różna w każdej
-- instalacji).
CREATE TRIGGER trg_decyzja_paczki_entity_id
AFTER INSERT ON decyzja_paczki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE decyzja_paczki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
