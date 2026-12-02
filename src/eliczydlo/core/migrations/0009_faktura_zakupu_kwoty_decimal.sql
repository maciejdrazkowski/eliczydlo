-- Migracja 0009: naprawa: 
-- `faktura_zakupu.netto/vat/brutto` były REAL —
-- jedyne kwoty pieniężne w całym schemacie trzymane jako float zamiast
-- Decimal-w-TEXT (kwoty wyłącznie Decimal).
-- Przegląd WSZYSTKICH migracji 0001-0008 nie znalazł innej kolumny
-- pieniężnej REAL — to jedyne trzy.
--
-- Konwersja przez standardową procedurę SQLite dla zmiany typu kolumny
-- (SQLite nie ma ALTER COLUMN): nowa tabela, przepisanie danych,
-- podmiana nazwy. `printf('%.2f', ...)` na istniejących wartościach
-- REAL daje bezstratną (dla kwoty w groszach) reprezentację TEXT —
-- 1000.0 staje się '1000.00', nigdy '1000.0000000001' (artefakt
-- reprezentacji binarnej REAL naprawiony w locie, nie przeniesiony
-- dalej). Nawet na pustej tabeli ta migracja musi być bezpieczna dla
-- przyszłych danych, więc konwersja jest pełna, nie warunkowa na pustej tabeli.
--
-- Kolejność zgodna z udokumentowaną procedurą SQLite (pragma foreign_keys
-- OFF na czas przebudowy, bo `rejestr_vat_zakup` i `wyciag_pozycja` mają
-- FOREIGN KEY na `faktura_zakupu (id)` — ta migracja nie rusza id, więc
-- referencje zostają poprawne po podmianie nazwy tabeli).

PRAGMA foreign_keys = OFF;

CREATE TABLE faktura_zakupu_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nr_ksef TEXT NOT NULL UNIQUE,
    numer_faktury TEXT NOT NULL,
    sprzedawca_nip TEXT,
    sprzedawca_nazwa TEXT,
    nabywca_nip TEXT,
    data_wystawienia TEXT NOT NULL,
    data_przyjecia_ksef TEXT NOT NULL,
    data_nadania_numeru TEXT NOT NULL,
    data_trwalego_zapisu TEXT NOT NULL,
    netto TEXT NOT NULL,
    vat TEXT NOT NULL,
    brutto TEXT NOT NULL,
    waluta TEXT NOT NULL,
    tryb_wystawienia TEXT,
    rodzaj_faktury TEXT,
    sciezka_xml TEXT NOT NULL,
    hash_sha256_ksef TEXT,
    hash_sha256_zgodny INTEGER,
    status_walidacji_xsd TEXT NOT NULL DEFAULT 'nieznany'
        CHECK (status_walidacji_xsd IN ('ok', 'blad', 'nieznany')),
    bledy_walidacji_xsd TEXT,
    status_ksiegowania TEXT NOT NULL DEFAULT 'niezaksiegowana'
        CHECK (status_ksiegowania IN ('niezaksiegowana', 'zaksiegowana')),
    pobrano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT INTO faktura_zakupu_nowa (
    id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
    data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
    netto, vat, brutto, waluta, tryb_wystawienia, rodzaj_faktury, sciezka_xml,
    hash_sha256_ksef, hash_sha256_zgodny, status_walidacji_xsd, bledy_walidacji_xsd,
    status_ksiegowania, pobrano_ts
)
SELECT
    id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
    data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
    printf('%.2f', netto), printf('%.2f', vat), printf('%.2f', brutto),
    waluta, tryb_wystawienia, rodzaj_faktury, sciezka_xml,
    hash_sha256_ksef, hash_sha256_zgodny, status_walidacji_xsd, bledy_walidacji_xsd,
    status_ksiegowania, pobrano_ts
FROM faktura_zakupu;

DROP TABLE faktura_zakupu;

ALTER TABLE faktura_zakupu_nowa RENAME TO faktura_zakupu;

CREATE INDEX IF NOT EXISTS idx_faktura_zakupu_data_trwalego_zapisu
    ON faktura_zakupu (data_trwalego_zapisu);

CREATE INDEX IF NOT EXISTS idx_faktura_zakupu_status_walidacji
    ON faktura_zakupu (status_walidacji_xsd);

PRAGMA foreign_key_check;

PRAGMA foreign_keys = ON;
