-- Migracja 0093: kartoteka statusu VAT spółki z o.o.
--
-- `profil_podatkowy` (migracja 0026) opisuje podatnika PIT: każdy wiersz
-- wymaga formy opodatkowania liniowy|skala|ryczalt. Spółka nie ma formy PIT,
-- więc nie może mieć wiersza w tamtej tabeli, a rozszerzanie jej CHECK-a
-- albo wpisywanie spółce wymyślonej formy to zgadywanie (reguła twarda 5).
-- Migracja 0037 rozstrzygnęła to samo dla CIT: spółka dostaje osobną
-- kartotekę, a wspólny zostaje MECHANIZM (daty obowiązywania, NULL jako
-- „obowiązuje nadal”, wyzwalacze nakładania), nie tabela.
--
-- Tutaj: status VAT spółki (czynny|zwolniony|niezarejestrowany) z datą
-- początku i końca i z podstawą, skąd program to wie. Częstotliwości JPK
-- i urzędu skarbowego tu nie ma: spółka ich nie podaje w tym zakresie, a
-- program ich nie wymyśla.
--
-- Zapis idzie przez bramę formy prawnej (`uslugi.vat_spolki`), nie przez
-- ten schemat. Schemat pilnuje tylko daty, statusu i nakładania.

CREATE TABLE IF NOT EXISTS profil_vat_spolki (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = OBOWIĄZUJE NADAL. Każde porównanie MUSI iść przez
    -- `COALESCE(obowiazuje_do, '9999-12-31')`, jak w `profil_podatkowy`.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do)
        CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),

    -- Bez wartości domyślnej: status wpisuje człowiek, który sprawdził, czy
    -- spółka jest zarejestrowana jako czynny podatnik VAT albo zwolniona.
    status_vat TEXT NOT NULL
        CHECK (status_vat IN ('czynny', 'zwolniony', 'niezarejestrowany')),

    -- Skąd wiadomo, że status jest taki (np. zgłoszenie VAT-R albo
    -- rozpoczęcie działalności). Wpis bez źródła jest cudzą pamięcią.
    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Najwyżej jedna kartoteka otwarta: dwa wiersze bez daty końca dawałyby
-- dwie odpowiedzi na pytanie o status VAT tego samego dnia.
CREATE UNIQUE INDEX IF NOT EXISTS uq_profil_vat_spolki_otwarty
    ON profil_vat_spolki (obowiazuje_do)
    WHERE obowiazuje_do IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_profil_vat_spolki_nakladanie_insert
BEFORE INSERT ON profil_vat_spolki
WHEN EXISTS (
    SELECT 1 FROM profil_vat_spolki
     WHERE NEW.obowiazuje_od <= COALESCE(obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Kartoteki statusu VAT spółki nie mogą się nakładać — dzień wspólny dwóm wierszom dałby dwa statusy naraz.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_vat_spolki_nakladanie_update
BEFORE UPDATE OF obowiazuje_od, obowiazuje_do ON profil_vat_spolki
WHEN EXISTS (
    SELECT 1 FROM profil_vat_spolki
     WHERE id <> NEW.id
       AND NEW.obowiazuje_od <= COALESCE(obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Kartoteki statusu VAT spółki nie mogą się nakładać — dzień wspólny dwóm wierszom dałby dwa statusy naraz.');
END;

CREATE TRIGGER IF NOT EXISTS trg_profil_vat_spolki_entity_id
AFTER INSERT ON profil_vat_spolki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE profil_vat_spolki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
