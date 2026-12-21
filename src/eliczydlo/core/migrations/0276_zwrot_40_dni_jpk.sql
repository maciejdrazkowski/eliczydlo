-- Migracja 0276, dwie zmiany w jednym skrypcie (obie w tej samej transakcji):
--  1. zwrot nadwyżki na rachunek rozliczeniowy w 40 dni (art. 87 ust. 2 ustawy o VAT, pole P_560
--     w JPK_V7M(3) i JPK_V7K(3)); termin podstawowy, bez warunków z ust. 6–6e;
--  2. widok `v_zlozenie` pokazuje próbne wysyłki KSeF tylko ze środowiska produkcyjnego (ostatni blok).
--
-- Zmiana CHECK w SQLite wymaga przebudowy tabeli. Procedura jak w 0047: `foreign_keys` OFF,
-- nowa tabela pod nazwą tymczasową, kopia wierszy, stara tabela znika, nowa przejmuje nazwę.
-- Klucze obce `jpk_v7m_wysylka` i `jpk_v7k_wysylka` wskazują po nazwie `okres`, który się nie
-- zmienia, więc po podmianie są poprawne. Kolumny, wyzwalacze `entity_id` i CHECK z 0006, 0016,
-- 0057 i 0166 odtworzone jeden do jednego; jedyna zmiana to wartość `rozliczeniowy-40` w CHECK.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE jpk_v7m_deklaracja_0276_nowa (
    okres TEXT PRIMARY KEY,
    sciezka_xml TEXT NOT NULL,
    p_37_suma_podstaw TEXT NOT NULL,
    p_38_podatek_nalezny TEXT NOT NULL,
    p_48_podatek_naliczony TEXT NOT NULL,
    p_51_do_zaplaty TEXT NOT NULL,
    p_53_nadwyzka_naliczonego TEXT NOT NULL,
    p_62_do_przeniesienia TEXT NOT NULL,
    wygenerowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    p_54_zwrot TEXT,
    zwrot_termin TEXT
        CHECK (zwrot_termin IS NULL OR zwrot_termin IN (
            'rozliczeniowy-40', 'rozliczeniowy-25', 'vat-25', 'rozliczeniowy-180'
        ))
);

INSERT INTO jpk_v7m_deklaracja_0276_nowa (
    okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, p_48_podatek_naliczony,
    p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia, wygenerowano_ts,
    entity_id, p_54_zwrot, zwrot_termin
)
SELECT
    okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, p_48_podatek_naliczony,
    p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia, wygenerowano_ts,
    entity_id, p_54_zwrot, zwrot_termin
  FROM jpk_v7m_deklaracja;

DROP TABLE jpk_v7m_deklaracja;

ALTER TABLE jpk_v7m_deklaracja_0276_nowa RENAME TO jpk_v7m_deklaracja;

CREATE TRIGGER IF NOT EXISTS trg_jpk_v7m_deklaracja_entity_id
AFTER INSERT ON jpk_v7m_deklaracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_v7m_deklaracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE jpk_v7k_deklaracja_0276_nowa (
    okres TEXT PRIMARY KEY,
    z_deklaracja INTEGER NOT NULL CHECK (z_deklaracja IN (0, 1)),
    sciezka_xml TEXT NOT NULL,
    p_37_suma_podstaw TEXT,
    p_38_podatek_nalezny TEXT,
    p_48_podatek_naliczony TEXT,
    p_51_do_zaplaty TEXT,
    p_53_nadwyzka_naliczonego TEXT,
    p_62_do_przeniesienia TEXT,
    wygenerowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    p_54_zwrot TEXT,
    zwrot_termin TEXT
        CHECK (zwrot_termin IS NULL OR zwrot_termin IN (
            'rozliczeniowy-40', 'rozliczeniowy-25', 'vat-25', 'rozliczeniowy-180'
        ))
);

INSERT INTO jpk_v7k_deklaracja_0276_nowa (
    okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny,
    p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia,
    wygenerowano_ts, entity_id, p_54_zwrot, zwrot_termin
)
SELECT
    okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny,
    p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia,
    wygenerowano_ts, entity_id, p_54_zwrot, zwrot_termin
  FROM jpk_v7k_deklaracja;

DROP TABLE jpk_v7k_deklaracja;

ALTER TABLE jpk_v7k_deklaracja_0276_nowa RENAME TO jpk_v7k_deklaracja;

CREATE TRIGGER IF NOT EXISTS trg_jpk_v7k_deklaracja_entity_id
AFTER INSERT ON jpk_v7k_deklaracja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE jpk_v7k_deklaracja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Widok `v_zlozenie` z 0081 wycina wysyłki JPK po `srodowisko = 'prod'`, a gałąź KSeF nie
-- filtrowała po środowisku: próbna wysyłka na KSeF testowy pokazywała się jako przyjęte złożenie.
-- Definicja z 0081 odtworzona bez zmian, poza warunkiem `srodowisko = 'prod'` w gałęzi KSeF.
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
  AND wynik IN ('przyjeta', 'wyslana')
  AND srodowisko = 'prod';

COMMIT;

PRAGMA foreign_keys = ON;
