-- Migracja 0060: rozstrzygnięcie rozjazdu łańcucha sald przez użytkownika.
--
-- Rozjazd sald (`bank.salda.rozjazdy`) to zgodność otwarcia wyciągu z
-- zamknięciem POPRZEDNIEGO wyciągu tego samego rachunku. Gdy bank poprawi
-- wyciąg, program nie przepina pozycji sam: użytkownik zapisuje decyzję
-- „rozstrzygnięte" z uzasadnieniem. Decyzja dotyczy PARY (wyciąg, jego
-- poprzednik), a nie samego wyciągu. Przy samym `wyciag_id` decyzja
-- „brak wyciągu między A i C" po późniejszym imporcie B schowałaby nowy,
-- prawdziwy rozjazd B wobec C.
--
-- Tabela trzyma stan bieżący (jedna decyzja na parę); historię niesie
-- `dziennik_zdarzen`, jak przy `bank_propozycja_decyzja` (migracja 0059).

CREATE TABLE IF NOT EXISTS bank_rozjazd_decyzja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    wyciag_id INTEGER NOT NULL REFERENCES bank_wyciag (id),
    poprzedni_wyciag_id INTEGER NOT NULL REFERENCES bank_wyciag (id),

    uzasadnienie TEXT NOT NULL CHECK (length(trim(uzasadnienie)) > 0),
    rozstrzygnieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (wyciag_id, poprzedni_wyciag_id)
);

CREATE TRIGGER IF NOT EXISTS trg_bank_rozjazd_decyzja_entity_id
AFTER INSERT ON bank_rozjazd_decyzja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE bank_rozjazd_decyzja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
