-- Migracja 0066: ewidencja przychodów ryczałtowca (art. 12 ustawy o zryczałtowanym
-- podatku dochodowym, JPK_EWP(4)).
--
-- Wiersz to jeden przychód z jednym punktem art. 12 ust. 1. Stawka zapisana w
-- wierszu (`stawka_procent`, napis jak w polu K_9 JPK) to stawka obowiązująca w
-- dniu uzyskania przychodu w chwili wpisu: późniejsza zmiana rejestru reguł nie
-- przepisuje zapisanych przychodów, a JPK generuje się z tego, co zapisano.
--
-- Ewidencja jest tylko dopisywana (zasada dziennika). Korekta to osobny wiersz z
-- kwotą ujemną (rozporządzenie MFiG z 6.09.2025, Dz.U. 2025 poz. 1294, § 3 ust. 4 pkt 3 i § 4 ust. 4
-- i 5 przez analogię; sam znak minus to decyzja programu, bo rozporządzenie nie zawiera ogólnej reguły),
-- który w `korygowany_id` wskazuje wiersz pierwotny (wiersz nie-korektę, z kwotą
-- dodatnią). Korekty korekty nie ma: baza to odrzuca wyzwalaczem. Ograniczenia
-- sumy korekt i daty korekty (nie wcześniejszej niż wpis) pilnuje usługa `uslugi.ryczalt`.
-- Kwota jako napis dziesiętny (jak w `faktura_sprzedazy.netto`), data jako ISO.
-- `entity_id` wiąże wiersz z podmiotem tak jak w `faktura_import`.
--
-- Migracja nie jest jeszcze wdrożona, więc zmieniona na miejscu (zamiast kolejnej).

BEGIN;

CREATE TABLE ryczalt_przychod (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data_wpisu TEXT NOT NULL,
    data_uzyskania TEXT NOT NULL,
    numer_dowodu TEXT NOT NULL CHECK (length(numer_dowodu) BETWEEN 1 AND 256),
    kwota TEXT NOT NULL,
    punkt TEXT NOT NULL CHECK (punkt IN ('1', '2', '2a', '2b', '3', '5', '6', '7')),
    stawka_procent TEXT NOT NULL,
    korygowany_id INTEGER REFERENCES ryczalt_przychod (id),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (korygowany_id IS NULL AND CAST(kwota AS REAL) > 0)
        OR (korygowany_id IS NOT NULL AND CAST(kwota AS REAL) < 0)
    )
);

CREATE INDEX idx_ryczalt_przychod_data_uzyskania ON ryczalt_przychod (data_uzyskania);

CREATE TRIGGER trg_ryczalt_przychod_korekta_nie_koryguje_korekty
BEFORE INSERT ON ryczalt_przychod
WHEN NEW.korygowany_id IS NOT NULL
 AND EXISTS (
    SELECT 1 FROM ryczalt_przychod
     WHERE id = NEW.korygowany_id AND korygowany_id IS NOT NULL
 )
BEGIN
    SELECT RAISE(ABORT, 'ryczalt: korekty nie koryguje się korektą');
END;

CREATE TRIGGER trg_ryczalt_przychod_entity_id
AFTER INSERT ON ryczalt_przychod
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ryczalt_przychod
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
