-- Migracja 0057: JPK_V7K — kwartalna deklaracja VAT z miesięczną ewidencją
-- (schemat JPK_V7K(3), CRD 2025/12/19/14089, obowiązująca od 1.02.2026).
--
-- Podatnik rozliczający się kwartalnie (mały podatnik, art. 99 ust. 2 i 3
-- ustawy o VAT) przesyła JPK_V7K za KAŻDY miesiąc kwartału: ewidencję za
-- dany miesiąc, a deklarację za cały kwartał tylko w pliku za ostatni
-- miesiąc kwartału. W schemie odpowiada temu Deklaracja z minOccurs="0" i
-- element Kwartal w jej nagłówku. Tabele poniżej są lustrzanym odbiciem
-- tabel JPK_V7M (migracja 0006 i 0015) — osobne, nie wspólne, bo klucz
-- `okres` znaczy tu plik za TEN miesiąc, a nie deklarację za miesiąc, i
-- bo `proba_wysylki_jpk` ma klucz obcy do `jpk_v7m_deklaracja`, do którego
-- wierszy okresów kwartalnego podatnika nie wolno dopisywać.
--
-- `z_deklaracja` rozstrzyga, czy plik za okres niesie deklarację kwartalną
-- (1 = ostatni miesiąc kwartału). Kolumny kwotowe P_xx są wtedy wypełnione,
-- a dla plików z samą ewidencją (0) zostają NULL — tabela ma pokazywać,
-- co naprawdę poszło w pliku, niezerosowany odpowiednik deklaracji.
--
-- Widok `v_zlozenie` nie ma zależności, więc DROP + CREATE jest bezpieczne
-- (wzór 0042 i 0049); dostaje gałąź JPK_V7K czytaną z wysyłek
-- produkcyjnych, tak samo jak gałąź JPK_V7M. Status i znaczniki
-- przenoszone są według tej samej reguły co dla V7M.

CREATE TABLE IF NOT EXISTS jpk_v7k_deklaracja (
    okres TEXT PRIMARY KEY,               -- 'YYYY-MM', miesiąc pliku
    z_deklaracja INTEGER NOT NULL CHECK (z_deklaracja IN (0, 1)),
    sciezka_xml TEXT NOT NULL,
    -- Kwoty deklaracji kwartalnej jako TEXT (Decimal); NULL, gdy plik
    -- niesie tylko ewidencję (z_deklaracja = 0).
    p_37_suma_podstaw TEXT,
    p_38_podatek_nalezny TEXT,
    p_48_podatek_naliczony TEXT,
    p_51_do_zaplaty TEXT,
    p_53_nadwyzka_naliczonego TEXT,
    p_62_do_przeniesienia TEXT,           -- staje się P_39 deklaracji za kolejny kwartał
    wygenerowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_jpk_v7k_deklaracja_entity_id
AFTER INSERT ON jpk_v7k_deklaracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_v7k_deklaracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS jpk_v7k_wysylka (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL REFERENCES jpk_v7k_deklaracja (okres),
    tryb_autoryzacji TEXT NOT NULL CHECK (tryb_autoryzacji IN ('token_eus', 'dane_autoryzujace')),
    srodowisko TEXT NOT NULL DEFAULT 'test' CHECK (srodowisko IN ('test', 'prod')),
    status TEXT NOT NULL DEFAULT 'wyslane'
        CHECK (status IN ('wyslane', 'przetworzone', 'odrzucone')),
    numer_referencyjny TEXT,
    upo_ref TEXT,
    sciezka_upo TEXT,
    komunikat_bledu TEXT,
    wyslano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_jpk_v7k_wysylka_okres ON jpk_v7k_wysylka (okres);

CREATE TRIGGER IF NOT EXISTS trg_jpk_v7k_wysylka_entity_id
AFTER INSERT ON jpk_v7k_wysylka
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_v7k_wysylka
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Zamiar wysyłki przed żądaniem HTTP: ta sama reguła nierozstrzygniętej
-- próby co `proba_wysylki_jpk` (migracja 0015) — druga deklaracja za ten
-- sam okres kwartalnego podatnika jest tak samo groźna jak przy V7M.
CREATE TABLE IF NOT EXISTS proba_wysylki_jpk_v7k (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL REFERENCES jpk_v7k_deklaracja (okres),
    srodowisko TEXT NOT NULL,
    tryb_autoryzacji TEXT NOT NULL
        CHECK (tryb_autoryzacji IN ('token_eus', 'dane_autoryzujace')),
    rozpoczeto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zakonczono_ts TEXT,
    wynik TEXT CHECK (wynik IN ('przetworzone', 'wyslane', 'odrzucone')),
    numer_referencyjny TEXT,
    szczegoly TEXT,
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_proba_wysylki_jpk_v7k_okres
    ON proba_wysylki_jpk_v7k (okres);

CREATE TRIGGER IF NOT EXISTS trg_proba_wysylki_jpk_v7k_entity_id
AFTER INSERT ON proba_wysylki_jpk_v7k
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE proba_wysylki_jpk_v7k
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

DROP VIEW IF EXISTS v_zlozenie;

CREATE VIEW v_zlozenie AS
SELECT
    'zus_i_inne' AS zrodlo_wiersza,
    kanal,
    rodzaj,
    okres,
    identyfikator,
    kwota,
    zlozono,
    status,
    zrodlo,
    sciezka_potwierdzenia,
    sha256_pliku,
    entity_id
FROM zlozenie

UNION ALL

SELECT
    'jpk' AS zrodlo_wiersza,
    'jpk_v7m' AS kanal,
    'JPK_V7M' AS rodzaj,
    okres,
    numer_referencyjny AS identyfikator,
    NULL AS kwota,
    wyslano_ts AS zlozono,
    CASE status
        WHEN 'przetworzone' THEN 'przyjete'
        WHEN 'odrzucone' THEN 'odrzucone'
        ELSE 'wyslane'
    END AS status,
    'program' AS zrodlo,
    sciezka_upo AS sciezka_potwierdzenia,
    NULL AS sha256_pliku,
    '' AS entity_id
FROM jpk_v7m_wysylka
WHERE srodowisko = 'prod'

UNION ALL

SELECT
    'jpk' AS zrodlo_wiersza,
    'jpk_v7k' AS kanal,
    'JPK_V7K' AS rodzaj,
    okres,
    numer_referencyjny AS identyfikator,
    NULL AS kwota,
    wyslano_ts AS zlozono,
    CASE status
        WHEN 'przetworzone' THEN 'przyjete'
        WHEN 'odrzucone' THEN 'odrzucone'
        ELSE 'wyslane'
    END AS status,
    'program' AS zrodlo,
    sciezka_upo AS sciezka_potwierdzenia,
    NULL AS sha256_pliku,
    '' AS entity_id
FROM jpk_v7k_wysylka
WHERE srodowisko = 'prod'

UNION ALL

SELECT
    'ksef' AS zrodlo_wiersza,
    'ksef' AS kanal,
    'Faktura KSeF' AS rodzaj,
    NULL AS okres,
    nr_ksef AS identyfikator,
    NULL AS kwota,
    zakonczono_ts AS zlozono,
    CASE wynik
        WHEN 'przyjeta' THEN 'przyjete'
        WHEN 'odrzucona' THEN 'odrzucone'
        ELSE 'wyslane'
    END AS status,
    'program' AS zrodlo,
    NULL AS sciezka_potwierdzenia,
    NULL AS sha256_pliku,
    '' AS entity_id
FROM proba_wysylki_ksef
WHERE zakonczono_ts IS NOT NULL
  AND wynik IN ('przyjeta', 'wyslana');
