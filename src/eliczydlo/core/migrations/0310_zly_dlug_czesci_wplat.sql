-- Migracja 0310: ulga na złe długi po częściowej zapłacie (art. 18f ust. 17 CIT).
--
-- POWÓD. Migracja 0196 ujmowała korektę odwrotną (etap 'rozliczenie') jednym wierszem na
-- rozrachunek i dopiero po zapłacie w całości. Ustawa w ust. 17 każe stosować przepisy także do
-- części wierzytelności, więc każda wpłata po wpisie 90. dnia dostaje własne odwrócenie, w okresie
-- tej wpłaty.
--
-- ZMIANY W TABELI.
--   * Zdjęty UNIQUE (rozrachunek_id, etap): etap 'rozliczenie' może wystąpić wiele razy. Jedyność
--     etapu 'dzien_90' pilnuje indeks częściowy poniżej.
--   * rozliczenie_id: wpłata, z której powstało odwrócenie (etap 'rozliczenie'). Wiersze sprzed tej
--     migracji mają NULL, bo ich wpłat nie da się przypisać pewnie.
--   * podstawa_grosze: saldo rozrachunku w chwili wpisu 90. dnia, w groszach (etap 'dzien_90').
--   * granica_rozliczenia_id: najwyższe id wpłaty rozrachunku w chwili wpisu 90. dnia (etap
--     'dzien_90'). Wpłaty o większym id są po wpisie, więc tylko one podlegają odwróceniu.
--
-- WIERSZE SPRZED MIGRACJI. Chwila wpisu nie była zapisywana. Granicą jest najwyższe id wpłaty
-- utworzonej nie później niż wiersz korekty 90. dnia. Gdy rozrachunek ma już odwrócenie etapu
-- 'rozliczenie', granicą jest najwyższe id wpłaty: stary wiersz odwracał całą korektę, więc
-- żadna wpłata nie zostaje do ujęcia i nie powstanie podwójne odwrócenie.
--
-- Procedura przebudowy jak w 0047: foreign_keys OFF na czas przebudowy, nowa tabela pod tymczasową
-- nazwą, stara znika, nowa przejmuje nazwę. Wyzwalacz niezmienności powstaje od nowa, bo ginie
-- razem ze starą tabelą.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE zly_dlug_cit_0310 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
    etap TEXT NOT NULL CHECK (etap IN ('dzien_90', 'rozliczenie')),
    roznica_id INTEGER NOT NULL UNIQUE REFERENCES roznica_podatkowa (id) ON DELETE CASCADE,
    data_ujecia TEXT NOT NULL,             -- 'YYYY-MM-DD'

    entity_id TEXT NOT NULL DEFAULT '',

    rozliczenie_id INTEGER UNIQUE REFERENCES rozliczenie_rozrachunku (id),
    podstawa_grosze INTEGER,
    granica_rozliczenia_id INTEGER,

    CHECK ((etap = 'dzien_90') = (podstawa_grosze IS NOT NULL)),
    CHECK ((etap = 'dzien_90') = (granica_rozliczenia_id IS NOT NULL)),
    CHECK (etap = 'rozliczenie' OR rozliczenie_id IS NULL)
);

-- Granica i podstawa liczą się w tym samym INSERT ... SELECT, nie w UPDATE po nim. CHECK sprawdza
-- wiersz od razu przy wstawieniu, więc wiersz 'dzien_90' z NULL w podstawie zostałby odrzucony.
-- Wartości są te same, które dawał UPDATE: podstawa to saldo po wpłatach do granicy włącznie.
WITH granica AS (
    SELECT z.id AS zly_id,
        CASE
            WHEN z.etap <> 'dzien_90' THEN NULL
            WHEN EXISTS (
                SELECT 1 FROM zly_dlug_cit AS o
                 WHERE o.rozrachunek_id = z.rozrachunek_id AND o.etap = 'rozliczenie'
            ) THEN (
                SELECT COALESCE(MAX(rr.id), 0)
                  FROM rozliczenie_rozrachunku AS rr
                 WHERE rr.rozrachunek_id = z.rozrachunek_id
            )
            ELSE (
                SELECT COALESCE(MAX(rr.id), 0)
                  FROM rozliczenie_rozrachunku AS rr
                 WHERE rr.rozrachunek_id = z.rozrachunek_id
                   AND rr.utworzono_ts <= (SELECT rp.utworzono FROM roznica_podatkowa AS rp WHERE rp.id = z.roznica_id)
            )
        END AS granica_id
      FROM zly_dlug_cit AS z
)
INSERT INTO zly_dlug_cit_0310 (
    id, rozrachunek_id, etap, roznica_id, data_ujecia, entity_id,
    rozliczenie_id, podstawa_grosze, granica_rozliczenia_id
)
SELECT
    z.id, z.rozrachunek_id, z.etap, z.roznica_id, z.data_ujecia, z.entity_id,
    NULL,
    CASE
        WHEN z.etap <> 'dzien_90' THEN NULL
        ELSE MAX(
            0,
            (
                SELECT ABS(zp.kwota_grosze)
                  FROM rozrachunek AS r
                  JOIN zapis AS zp ON zp.id = r.zapis_id
                 WHERE r.id = z.rozrachunek_id
            ) - (
                SELECT COALESCE(SUM(rr.kwota_grosze), 0)
                  FROM rozliczenie_rozrachunku AS rr
                 WHERE rr.rozrachunek_id = z.rozrachunek_id
                   AND rr.id <= g.granica_id
            )
        )
    END,
    g.granica_id
  FROM zly_dlug_cit AS z
  JOIN granica AS g ON g.zly_id = z.id;

DROP TABLE zly_dlug_cit;

ALTER TABLE zly_dlug_cit_0310 RENAME TO zly_dlug_cit;

CREATE UNIQUE INDEX IF NOT EXISTS ux_zly_dlug_cit_dzien_90
    ON zly_dlug_cit (rozrachunek_id) WHERE etap = 'dzien_90';

CREATE TRIGGER IF NOT EXISTS trg_zly_dlug_cit_niezmienny_update
BEFORE UPDATE ON zly_dlug_cit
BEGIN
    SELECT RAISE(ABORT, 'Wpis ulgi na złe długi jest częścią dowodu podatkowego i nie zmienia się po zapisie.');
END;

COMMIT;

-- Jak w 0047 i 0417: przebudowa wyłączyła klucze obce, więc wracają po zatwierdzeniu.
PRAGMA foreign_keys = ON;
