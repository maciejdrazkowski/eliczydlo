-- Migracja 0081: `zlozenie.kanal` dopuszcza 'jpk_v7k'.
--
-- Do tej migracji CHECK kanału (migracja 0038) dopuszczał wyłącznie
-- 'zus_dra', 'edeklaracje', 'ceidg' i 'inny' — kwartalny JPK_V7K nie miał
-- kanału, którym da się go odnotować w rejestrze ręcznym. Gałąź widoku
-- `v_zlozenie` (migracja 0057) opisuje wysyłki programu kanałem 'jpk_v7k',
-- a warunek złożenia `zlozenia.model.WARUNEK_JPK_V7K` liczy
-- `kanal = 'jpk_v7k' OR rodzaj = 'JPK_V7K'` — ręczny wpis o kanale 'inny'
-- przechodził tylko przez gałąź rodzaju, a rejestr miał dwie nazwy dla
-- tego samego toru złożenia. Po tej migracji `KANALY`
-- (`zlozenia/model.py`) i CHECK tabeli pokazują ten sam zestaw: odnotowanie
-- `zlozenia dodaj --kanal jpk_v7k --rodzaj JPK_V7K` trafia do kanału, który
-- predykat złożenia (`zlozono_warunkiem`, `czy_zlozono`) czyta tak samo jak
-- wysyłkę programu, a filtr `zlozenia lista --kanal jpk_v7k` i ekrany
-- odnotowania przyjmują wartość zgodną z widokiem.
--
-- SQLite nie umie zmienić CHECK istniejącej kolumny bez przebudowy całej
-- tabeli (ten sam powód w migracji 0029 przy `wplata.rodzaj`). Kolumny,
-- indeksy i wyzwalacz odtworzone jawnie według `sqlite_master` po 0057
-- (z `sha256_pliku` z migracji 0049); przebudowa tabeli w SQLite nie
-- kopiuje niczego, czego się jawnie nie wypisze. Widok `v_zlozenie`
-- odwołuje się do tabeli po nazwie, więc przy przebudowie zostaje
-- odtworzony z tekstu migracji 0057 — bez zmian treści.

BEGIN;

DROP VIEW IF EXISTS v_zlozenie;

CREATE TABLE zlozenie_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kanal TEXT NOT NULL
        CHECK (kanal IN ('zus_dra', 'edeklaracje', 'ceidg', 'jpk_v7k', 'inny')),
    rodzaj TEXT NOT NULL CHECK (length(rodzaj) > 0),
    okres TEXT CHECK (okres IS NULL OR length(okres) IN (4, 7)),
    identyfikator TEXT,
    kwota TEXT CHECK (kwota IS NULL OR length(kwota) > 0),
    zlozono TEXT NOT NULL CHECK (length(zlozono) >= 10),
    status TEXT NOT NULL
        CHECK (status IN ('wyslane', 'przyjete', 'odrzucone')),
    zrodlo TEXT NOT NULL CHECK (zrodlo IN ('program', 'recznie')),
    sciezka_potwierdzenia TEXT,
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',
    sha256_pliku TEXT
        CHECK (sha256_pliku IS NULL
               OR (length(sha256_pliku) = 64
                   AND sha256_pliku NOT GLOB '*[^0-9a-f]*'))
);

INSERT INTO zlozenie_nowa (
    id, kanal, rodzaj, okres, identyfikator, kwota, zlozono, status,
    zrodlo, sciezka_potwierdzenia, uwagi, utworzono, entity_id, sha256_pliku
)
SELECT
    id, kanal, rodzaj, okres, identyfikator, kwota, zlozono, status,
    zrodlo, sciezka_potwierdzenia, uwagi, utworzono, entity_id, sha256_pliku
FROM zlozenie;

DROP TABLE zlozenie;
ALTER TABLE zlozenie_nowa RENAME TO zlozenie;

-- DROP TABLE zabiera indeksy i wyzwalacz razem z tabelą — odtworzone
-- jawnie, tekst dosłownie ze `sqlite_master` sprzed przebudowy (wzór 0029).
CREATE INDEX IF NOT EXISTS idx_zlozenie_okres
    ON zlozenie (kanal, okres);

CREATE INDEX IF NOT EXISTS idx_zlozenie_entity
    ON zlozenie (entity_id);

CREATE TRIGGER trg_zlozenie_entity_id
AFTER INSERT ON zlozenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zlozenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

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

COMMIT;
