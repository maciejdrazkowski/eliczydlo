-- Migracja 0278: rejestr historii przyjmuje nabywcę bez polskiego NIP.
--
-- FA(3) pozwala na nabywcę z identyfikatorem zagranicznym (KodUE + NrVatUE, KodKraju + NrID)
-- albo z samym BrakID (konsument). Migracja 0055 trzymała `nabywca_nip TEXT NOT NULL`, więc
-- taka faktura nie dała się wstawić i cała partia padała w transakcji.
--
-- `nabywca_nip` staje się NULL-owalne, a `nabywca_identyfikator` niesie to, czym nabywca
-- się wylegitymował zamiast NIP-u: "UE <KodUE> <NrVatUE>", "ID <KodKraju|-> <NrID>" albo
-- "BRAK". Zawsze jest jedno z dwojga: CHECK pilnuje, że wiersz ma NIP albo identyfikator.
--
-- UNIQUE (numer, nabywca_nip) nie łapie NULL-i (w SQLite NULL-e są różne), więc dla wierszy
-- bez NIP-u osobny indeks częściowy: numer + identyfikator + nazwa nabywcy.
--
-- SQLite nie zmienia NOT NULL przez ALTER, więc tabela jest odtworzona jawnie (wzór 0081),
-- z zachowaniem id, danych, indeksu rok i wyzwalacza entity_id.

BEGIN;

CREATE TABLE faktura_import_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL,
    nabywca_nip TEXT,
    nabywca_identyfikator TEXT,
    rok INTEGER NOT NULL,
    data_wystawienia TEXT NOT NULL,
    data_sprzedazy TEXT,
    sprzedawca_nip TEXT NOT NULL,
    nabywca_nazwa TEXT NOT NULL,
    nabywca_adres TEXT,
    netto TEXT NOT NULL,
    vat TEXT NOT NULL,
    brutto TEXT NOT NULL,
    waluta TEXT NOT NULL DEFAULT 'PLN',
    termin_platnosci TEXT,
    sciezka_xml TEXT NOT NULL,
    plik_sha256 TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (numer, nabywca_nip),
    CHECK (nabywca_nip IS NOT NULL OR nabywca_identyfikator IS NOT NULL)
);

INSERT INTO faktura_import_nowa (
    id, numer, nabywca_nip, nabywca_identyfikator, rok, data_wystawienia, data_sprzedazy,
    sprzedawca_nip, nabywca_nazwa, nabywca_adres, netto, vat, brutto, waluta,
    termin_platnosci, sciezka_xml, plik_sha256, utworzono_ts, entity_id
)
SELECT
    id, numer, nabywca_nip, NULL, rok, data_wystawienia, data_sprzedazy,
    sprzedawca_nip, nabywca_nazwa, nabywca_adres, netto, vat, brutto, waluta,
    termin_platnosci, sciezka_xml, plik_sha256, utworzono_ts, entity_id
FROM faktura_import;

DROP TABLE faktura_import;
ALTER TABLE faktura_import_nowa RENAME TO faktura_import;

CREATE INDEX idx_faktura_import_rok ON faktura_import (rok);

CREATE UNIQUE INDEX ux_faktura_import_bez_nip
    ON faktura_import (numer, nabywca_identyfikator, nabywca_nazwa)
    WHERE nabywca_nip IS NULL;

CREATE TRIGGER trg_faktura_import_entity_id
AFTER INSERT ON faktura_import
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_import
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
