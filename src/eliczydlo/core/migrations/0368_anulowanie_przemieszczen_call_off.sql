-- Migracja 0368: anulowanie przemieszczeń i magazynu call-off (gałąź W68, uwaga R006#1).
-- Przemieszczenie, wysyłka call-off i zdarzenie wysyłki miały tylko INSERT: błędna kwota albo podwójny
-- wpis szły do JPK_V7M i VAT-UE na stałe. Anulowany wiersz zostaje z numerem (numer się nie zwalnia),
-- a JPK, VAT-UE, limit zwolnienia i zaległości go pomijają. Wiersze sprzed migracji mają NULL, tak jak
-- przy `rejestr_vat_wewnetrzny` (0275, część 3).

BEGIN;

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

ALTER TABLE rejestr_vat_call_off ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

ALTER TABLE rejestr_vat_call_off_zdarzenie ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);

-- Wyłączenie z art. 13 ust. 4 (uwagi R006#6 i R006#7): opis i ilość towaru to dane identyfikacji z art. 109 ust. 9
-- pkt 1 ustawy o VAT. `wylaczenie_id` wskazuje wyłączenie, z którego powstało WDT dnia ustania (art. 13 ust. 5 i
-- art. 20 ust. 4). Wyłączenia zapisane przed migracją mają NULL w opisie i ilości (program ich nie zgaduje).
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN opis TEXT
    CHECK (opis IS NULL OR length(trim(opis)) > 0);

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN ilosc TEXT
    CHECK (ilosc IS NULL OR length(trim(ilosc)) > 0);

ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN wylaczenie_id INTEGER REFERENCES rejestr_vat_przemieszczenie (id);

-- Ewidencja magazynu call-off (uwaga R006#11): adres magazynu, opis i ilość towaru (art. 109 ust. 11c ustawy
-- o VAT, art. 54a ust. 1 rozporządzenia 282/2011). Wysyłki zapisane przed migracją mają NULL: program ich nie uzupełnia.
ALTER TABLE rejestr_vat_call_off ADD COLUMN adres_magazynu TEXT
    CHECK (adres_magazynu IS NULL OR length(trim(adres_magazynu)) > 0);

ALTER TABLE rejestr_vat_call_off ADD COLUMN opis TEXT
    CHECK (opis IS NULL OR length(trim(opis)) > 0);

ALTER TABLE rejestr_vat_call_off ADD COLUMN ilosc TEXT
    CHECK (ilosc IS NULL OR length(trim(ilosc)) > 0);

-- Częściowe prawo do odliczenia przy WNT z przemieszczenia (uwaga R006#8, art. 90 ustawy o VAT). CHECK z 0243
-- zna tylko `pelne` i `brak`, a SQLite nie zmienia CHECK bez przebudowy, więc tabela idzie przez kopię jak
-- w 0243. Proporcja (0 < p < 1) to Decimal jak w `rejestr_vat_zakup`; K_42 idzie w pełnej wysokości netto,
-- K_43 = VAT × proporcja, zaokrąglone do grosza. Przemieszczenia zapisane przed migracją mają proporcję NULL.
-- Tylko `wylaczenie_id` wskazuje tę tabelę (sama siebie), inne tabele nie mają klucza obcego na nią.
ALTER TABLE rejestr_vat_przemieszczenie RENAME TO rejestr_vat_przemieszczenie_przed_0368;

CREATE TABLE rejestr_vat_przemieszczenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,
    dowod_sprzedazy TEXT NOT NULL UNIQUE,
    data_przemieszczenia TEXT NOT NULL,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wdt', 'wnt', 'wylaczenie')),
    podstawa TEXT NOT NULL,
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),
    nr_vat_ue TEXT,
    wartosc TEXT NOT NULL,
    stawka TEXT CHECK (stawka IN ('23', '8', '5') OR stawka IS NULL),
    prawo_do_odliczenia TEXT
        CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak') OR prawo_do_odliczenia IS NULL),
    proporcja_odliczenia TEXT
        CHECK (proporcja_odliczenia IS NULL
            OR (CAST(proporcja_odliczenia AS REAL) > 0 AND CAST(proporcja_odliczenia AS REAL) < 1)),
    data_powrotu TEXT,
    powod_braku_vat TEXT,
    call_off_id INTEGER REFERENCES rejestr_vat_call_off (id),
    k_21 TEXT,
    k_23 TEXT,
    k_24 TEXT,
    k_42 TEXT,
    k_43 TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    anulowany_powod TEXT CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0),
    opis TEXT CHECK (opis IS NULL OR length(trim(opis)) > 0),
    ilosc TEXT CHECK (ilosc IS NULL OR length(trim(ilosc)) > 0),
    wylaczenie_id INTEGER REFERENCES rejestr_vat_przemieszczenie (id),
    CHECK (
        (rodzaj = 'wdt' AND nr_vat_ue IS NOT NULL AND k_21 IS NOT NULL
            AND k_23 IS NULL AND k_24 IS NULL AND k_42 IS NULL AND k_43 IS NULL
            AND stawka IS NULL AND prawo_do_odliczenia IS NULL AND proporcja_odliczenia IS NULL
            AND powod_braku_vat IS NULL)
        OR (rodzaj = 'wnt' AND nr_vat_ue IS NOT NULL AND k_21 IS NULL
            AND k_23 IS NOT NULL AND k_24 IS NOT NULL AND stawka IS NOT NULL
            AND powod_braku_vat IS NULL AND call_off_id IS NULL AND (
                (prawo_do_odliczenia = 'pelne' AND proporcja_odliczenia IS NULL
                    AND k_42 IS NOT NULL AND k_43 IS NOT NULL)
                OR (prawo_do_odliczenia = 'czesciowe' AND proporcja_odliczenia IS NOT NULL
                    AND k_42 IS NOT NULL AND k_43 IS NOT NULL)
                OR (prawo_do_odliczenia = 'brak' AND proporcja_odliczenia IS NULL
                    AND k_42 IS NULL AND k_43 IS NULL)))
        OR (rodzaj = 'wylaczenie' AND k_21 IS NULL AND k_23 IS NULL AND k_24 IS NULL
            AND k_42 IS NULL AND k_43 IS NULL AND stawka IS NULL
            AND prawo_do_odliczenia IS NULL AND proporcja_odliczenia IS NULL AND nr_vat_ue IS NULL
            AND powod_braku_vat IS NOT NULL AND call_off_id IS NULL)
    )
);

INSERT INTO rejestr_vat_przemieszczenie (
    id, okres, dowod_sprzedazy, data_przemieszczenia, rodzaj, podstawa, kraj, nr_vat_ue, wartosc, stawka,
    prawo_do_odliczenia, data_powrotu, powod_braku_vat, call_off_id, k_21, k_23, k_24, k_42, k_43,
    utworzono_ts, entity_id, anulowany_powod, opis, ilosc, wylaczenie_id
)
SELECT
    id, okres, dowod_sprzedazy, data_przemieszczenia, rodzaj, podstawa, kraj, nr_vat_ue, wartosc, stawka,
    prawo_do_odliczenia, data_powrotu, powod_braku_vat, call_off_id, k_21, k_23, k_24, k_42, k_43,
    utworzono_ts, entity_id, anulowany_powod, opis, ilosc, wylaczenie_id
  FROM rejestr_vat_przemieszczenie_przed_0368;

DROP TABLE rejestr_vat_przemieszczenie_przed_0368;

CREATE INDEX idx_rejestr_vat_przemieszczenie_okres ON rejestr_vat_przemieszczenie (okres);

CREATE TRIGGER trg_rejestr_vat_przemieszczenie_entity_id
AFTER INSERT ON rejestr_vat_przemieszczenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_przemieszczenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Dowód wywozu do WDT z przemieszczenia (art. 42 ust. 1 pkt 2 i ust. 14 ustawy o VAT). Wpisuje się po fakcie, a bez
-- niego JPK i VAT-UE za okres WDT nie wychodzą. NULL dla wszystkich rodzajów poza WDT i dla WDT bez dowodu.
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN dowod_wywozu_data TEXT
    CHECK (dowod_wywozu_data IS NULL OR length(dowod_wywozu_data) = 10);
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN dowod_wywozu_dokument TEXT
    CHECK (dowod_wywozu_dokument IS NULL OR length(trim(dowod_wywozu_dokument)) > 0);

-- Wycofanie dostawy z art. 17 ust. 1 pkt 5 (uwaga R006#4): wiersze sprzedaży i zakupu rejestru VAT oraz faktura
-- dostają znacznik anulowania z powodem i datą. Wiersze zostają (nie są kasowane), a JPK i KPiR ich nie liczą.
-- Storno kosztu w KPiR idzie osobnym wpisem. Faktura dostaje też zwolniony klucz `nr_ksef` (patrz
-- `rejestr_vat.towar_art17.anuluj_dostawe`), więc ta sama faktura może być wpisana ponownie.
ALTER TABLE rejestr_vat_dostawa_art17 ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE rejestr_vat_dostawa_art17 ADD COLUMN anulowano_data TEXT
    CHECK (anulowano_data IS NULL OR length(anulowano_data) = 10);

ALTER TABLE rejestr_vat_zakup ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE rejestr_vat_zakup ADD COLUMN anulowano_data TEXT
    CHECK (anulowano_data IS NULL OR length(anulowano_data) = 10);

ALTER TABLE faktura_zakupu ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE faktura_zakupu ADD COLUMN anulowano_data TEXT
    CHECK (anulowano_data IS NULL OR length(anulowano_data) = 10);

-- Stawka krajowa WDT z przemieszczenia (uwaga R006#5, art. 42 ust. 12 ustawy o VAT). Program jej nie zna: podaje ją
-- użytkownik (`rejestr-vat przemieszczenie-stawka`). Potrzebna dopiero w okresie, w którym dostawa wchodzi ze stawką krajową.
-- Wiersze WNT i wylaczenia zostają NULL; sprawdza to kod (`rejestr_vat.przemieszczenia.zapisz_stawke_krajowa`).
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN stawka_krajowa TEXT
    CHECK (stawka_krajowa IS NULL OR stawka_krajowa IN ('23', '8', '5'));

COMMIT;
