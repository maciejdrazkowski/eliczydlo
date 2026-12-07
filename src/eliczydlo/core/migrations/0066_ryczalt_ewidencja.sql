-- Migracja 0066: ewidencja przychodów ryczałtowca (art. 12 ustawy o zryczałtowanym
-- podatku dochodowym, JPK_EWP(4)).
--
-- Wiersz to jeden przychód z jednym punktem art. 12 ust. 1. Stawka zapisana w
-- wierszu (`stawka_procent`, napis jak w polu K_9 JPK) to stawka obowiązująca w
-- dniu uzyskania przychodu w chwili wpisu: późniejsza zmiana rejestru reguł nie
-- przepisuje zapisanych przychodów, a JPK generuje się z tego, co zapisano.
--
-- Ewidencja jest tylko dopisywana (zasada dziennika). Korekta to osobny wpis, nie
-- edycja. Kwota jako napis dziesiętny (jak w `faktura_sprzedazy.netto`), data
-- jako ISO. `entity_id` wiąże wiersz z podmiotem tak jak w `faktura_import`.

BEGIN;

CREATE TABLE ryczalt_przychod (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data_wpisu TEXT NOT NULL,
    data_uzyskania TEXT NOT NULL,
    numer_dowodu TEXT NOT NULL CHECK (length(numer_dowodu) BETWEEN 1 AND 256),
    kwota TEXT NOT NULL,
    punkt TEXT NOT NULL CHECK (punkt IN ('1', '2', '2a', '2b', '3', '5', '6', '7')),
    stawka_procent TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX idx_ryczalt_przychod_data_uzyskania ON ryczalt_przychod (data_uzyskania);

CREATE TRIGGER trg_ryczalt_przychod_entity_id
AFTER INSERT ON ryczalt_przychod
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ryczalt_przychod
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
