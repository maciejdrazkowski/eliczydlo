-- Migracja 0002: — faktury zakupowe pobrane z KSeF + stan ciągłości
-- pobierania.
--
-- nr_ksef jest kluczem naturalnym (idempotencja pull-a). Oryginał XML
-- zapisywany jest nienaruszony w 20_BIEZACE/2026/koszty/ — sciezka_xml
-- tylko wskazuje na plik, nie duplikuje treści w bazie.
--
-- Faktura, która nie przechodzi walidacji XSD FA(3), NIE jest odrzucana —
-- jest zapisywana z status_walidacji_xsd='blad' (kwarantanna logiczna,
-- zadanie A punkt 5) i raportowana, żeby pojedynczy zły dokument nie
-- zatrzymywał całego przebiegu pull-a.

CREATE TABLE IF NOT EXISTS faktura_zakupu (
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
    netto REAL NOT NULL,
    vat REAL NOT NULL,
    brutto REAL NOT NULL,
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

CREATE INDEX IF NOT EXISTS idx_faktura_zakupu_data_trwalego_zapisu
    ON faktura_zakupu (data_trwalego_zapisu);

CREATE INDEX IF NOT EXISTS idx_faktura_zakupu_status_walidacji
    ON faktura_zakupu (status_walidacji_xsd);

-- Ciągłość pobierania (zadanie A punkt 3): jeden wiersz na środowisko —
-- obsługuje wyłącznie zakupy (SubjectType=Subject2), więc nie ma
-- potrzeby śledzenia innych typów podmiotu tutaj.
CREATE TABLE IF NOT EXISTS ksef_stan_pobierania (
    srodowisko TEXT PRIMARY KEY,
    ostatnia_data_do TEXT NOT NULL,
    aktualizowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
