-- Migracja 0055: rejestr historii zaimportowanej z innego programu.
--
-- Faktury z plików XML FA(3) przyjęte przez `import-historii fa3` trafiają
-- tu, a nie do `faktura_sprzedazy`: tam numeracja (UNIQUE(seria, rok,
-- nr_w_roku), ciągła FV/{rok}/{n}) i statusy ('robocza'/'wyslana'/
-- 'przyjeta'/'odrzucona'/'offline') opisują faktury WYSTAWIONE w tym
-- programie i ich drogę przez KSeF. Importowana historia ma numery z
-- programu, z którego przychodzi, nigdy nie idzie do KSeF i nie może
-- przesunąć numeracji ani wpaść w dosyłkę albo szkic. UNIQUE (numer,
-- nabywca_nip) jest ostateczną strażą duplikatów przed wierszem (podgląd
-- odmawia wcześniej; CHECK pilnuje, że stan odpowiada temu, co widział
-- użytkownik w podglądzie).
--
-- Kwoty jako napis dziesiętny (jak w `faktura_sprzedazy.netto/vat/brutto`),
-- kopia pliku XML w `dane/zalaczniki/import-historii/` (poza gitem, w kopii
-- zapasowej), `plik_sha256` wiże wiersz z bajtami pliku podanego w podglądzie.

BEGIN;

CREATE TABLE faktura_import (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numer TEXT NOT NULL,
    nabywca_nip TEXT NOT NULL,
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
    UNIQUE (numer, nabywca_nip)
);

CREATE INDEX idx_faktura_import_rok ON faktura_import (rok);

CREATE TRIGGER trg_faktura_import_entity_id
AFTER INSERT ON faktura_import
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE faktura_import
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
