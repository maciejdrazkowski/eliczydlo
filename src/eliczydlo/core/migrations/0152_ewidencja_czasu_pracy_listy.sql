-- Migracja 0152: ewidencja czasu pracy pracownika na liście płac (art. 149 § 1 Kodeksu pracy).
-- Jedna ewidencja na parę (lista, umowa): godziny przepracowane i wymiar godzin za miesiąc należności.
-- Wpisuje płatnik, program ich nie wylicza. Bez ewidencji nie ma wpisu wynagrodzenia za czas choroby na liście.

BEGIN;

CREATE TABLE IF NOT EXISTS ewidencja_czasu_pracy_listy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Tekst dziesiętny z dwoma miejscami po przecinku, ta sama postać co kwoty listy.
    godziny_przepracowane TEXT NOT NULL CHECK (
        godziny_przepracowane GLOB '[0-9]*.[0-9][0-9]'
        AND godziny_przepracowane NOT GLOB '*[^0-9.]*'
        AND godziny_przepracowane NOT GLOB '*.*.*'
    ),

    godziny_wymiaru TEXT NOT NULL CHECK (
        godziny_wymiaru GLOB '[0-9]*.[0-9][0-9]'
        AND godziny_wymiaru NOT GLOB '*[^0-9.]*'
        AND godziny_wymiaru NOT GLOB '*.*.*'
        AND CAST(godziny_wymiaru AS REAL) > 0
    ),

    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (lista_plac_id, umowa_placowa_id)
);

CREATE TRIGGER IF NOT EXISTS trg_ewidencja_czasu_pracy_listy_entity_id
AFTER INSERT ON ewidencja_czasu_pracy_listy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ewidencja_czasu_pracy_listy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
