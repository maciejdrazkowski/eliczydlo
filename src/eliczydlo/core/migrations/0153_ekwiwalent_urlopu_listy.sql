-- Migracja 0153: ekwiwalent pieniężny za niewykorzystany urlop wpisany na liście płac (art. 171 § 1 i 4 Kodeksu pracy).
-- Jeden ekwiwalent na parę (lista, umowa). Kwota wchodzi do brutto pozycji tej umowy na liście, a wypłata
-- idzie w terminie wypłaty wynagrodzenia (art. 85). `wspolczynnik` i `suma_wynagrodzen` zostają z wpisu,
-- żeby wydruk i kontrola pokazywały, czym kwota policzona.

BEGIN;

CREATE TABLE IF NOT EXISTS ekwiwalent_urlopu_listy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Liczba dni niewykorzystanego urlopu (1–999).
    dni INTEGER NOT NULL CHECK (dni BETWEEN 1 AND 999),

    -- Suma miesięcznych wynagrodzeń z § 15-17 rozporządzenia urlopowego, tekst dziesiętny.
    suma_wynagrodzen TEXT NOT NULL CHECK (
        suma_wynagrodzen GLOB '[0-9]*.[0-9][0-9]'
        AND suma_wynagrodzen NOT GLOB '*[^0-9.]*'
        AND suma_wynagrodzen NOT GLOB '*.*.*'
    ),

    -- Współczynnik z § 19 ust. 2-3 dla roku listy i wymiaru etatu, dziesięć miejsc po przecinku. Kwota jest
    -- policzona z tej samej wartości, więc wiersz odtwarza się z własnych kolumn.
    wspolczynnik TEXT NOT NULL CHECK (
        wspolczynnik GLOB '[0-9]*.[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
        AND wspolczynnik NOT GLOB '*[^0-9.]*'
        AND wspolczynnik NOT GLOB '*.*.*'
        AND CAST(wspolczynnik AS REAL) > 0
    ),

    kwota TEXT NOT NULL CHECK (
        kwota GLOB '[0-9]*.[0-9][0-9]'
        AND kwota NOT GLOB '*[^0-9.]*'
        AND kwota NOT GLOB '*.*.*'
    ),

    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (lista_plac_id, umowa_placowa_id)
);

CREATE TRIGGER IF NOT EXISTS trg_ekwiwalent_urlopu_listy_entity_id
AFTER INSERT ON ekwiwalent_urlopu_listy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ekwiwalent_urlopu_listy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
