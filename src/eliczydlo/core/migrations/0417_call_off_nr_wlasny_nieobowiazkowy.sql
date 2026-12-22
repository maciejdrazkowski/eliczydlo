-- Numer VAT UE podatnika w kraju magazynu nie jest warunkiem wysyłki call-off: art. 13h ust. 2 ustawy o VAT
-- wymienia rejestrację w Polsce, brak siedziby w kraju magazynu, nabywcę i ewidencję, a nie numer własny
-- w tym kraju. Numer jest potrzebny dopiero przy WDT z art. 13 ust. 3 (ustanie warunków, rozliczenie po
-- terminie), a wtedy program go od wywołującego wymaga. Kolumna `nr_vat_wlasny` staje się NULL dla wysyłek
-- zapisanych bez numeru; istniejące wysyłki zachowują swój numer.
--
-- Przebudowa tabeli (nowa tabela pod tymczasową nazwą, kopia, DROP, RENAME) z wyłączonymi kluczami obcymi,
-- bo `rejestr_vat_call_off_zdarzenie` i `rejestr_vat_przemieszczenie` wskazują na tę tabelę. Kolumny i CHECK-i
-- są jak po 0243 i 0368; zmienia się tylko nullowalność `nr_vat_wlasny`.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE rejestr_vat_call_off_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa_nabywcy TEXT NOT NULL,
    nr_vat_nabywcy TEXT NOT NULL,
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),
    nr_vat_wlasny TEXT CHECK (nr_vat_wlasny IS NULL OR length(trim(nr_vat_wlasny)) > 0),
    data_wysylki TEXT NOT NULL,
    data_wprowadzenia TEXT NOT NULL,
    termin_przejecia TEXT NOT NULL,
    wartosc TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    anulowany_powod TEXT CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0),
    adres_magazynu TEXT CHECK (adres_magazynu IS NULL OR length(trim(adres_magazynu)) > 0),
    opis TEXT CHECK (opis IS NULL OR length(trim(opis)) > 0),
    ilosc TEXT CHECK (ilosc IS NULL OR length(trim(ilosc)) > 0),
    CHECK (data_wysylki <= data_wprowadzenia),
    CHECK (data_wprowadzenia < termin_przejecia)
);

INSERT INTO rejestr_vat_call_off_nowa (
    id, nazwa_nabywcy, nr_vat_nabywcy, kraj, nr_vat_wlasny, data_wysylki, data_wprowadzenia,
    termin_przejecia, wartosc, utworzono_ts, entity_id, anulowany_powod, adres_magazynu, opis, ilosc
)
SELECT
    id, nazwa_nabywcy, nr_vat_nabywcy, kraj, nr_vat_wlasny, data_wysylki, data_wprowadzenia,
    termin_przejecia, wartosc, utworzono_ts, entity_id, anulowany_powod, adres_magazynu, opis, ilosc
  FROM rejestr_vat_call_off;

DROP TABLE rejestr_vat_call_off;

ALTER TABLE rejestr_vat_call_off_nowa RENAME TO rejestr_vat_call_off;

CREATE TRIGGER trg_rejestr_vat_call_off_entity_id
AFTER INSERT ON rejestr_vat_call_off
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_call_off
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Kontrola kluczy obcych przed zatwierdzeniem, jak w 0047: osierocone dzieci (zdarzenia i przemieszczenia
-- wskazujące na wysyłkę) zatrzymują migrację zamiast przejść bez śladu.
CREATE TEMP TABLE _kontrola_0417 (
    ok INTEGER NOT NULL
        CONSTRAINT klucz_obcy_wskazuje_nieistniejacy_wiersz_uruchom_PRAGMA_foreign_key_check
        CHECK (ok = 1)
);

INSERT INTO _kontrola_0417 (ok)
SELECT 0 WHERE EXISTS (SELECT 1 FROM pragma_foreign_key_check('rejestr_vat_call_off_zdarzenie') WHERE "parent" = 'rejestr_vat_call_off')
            OR EXISTS (SELECT 1 FROM pragma_foreign_key_check('rejestr_vat_przemieszczenie') WHERE "parent" = 'rejestr_vat_call_off');

DROP TABLE _kontrola_0417;

COMMIT;

PRAGMA foreign_keys = ON;
