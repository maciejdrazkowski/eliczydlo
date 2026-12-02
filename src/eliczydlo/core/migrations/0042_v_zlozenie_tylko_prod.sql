-- Migracja 0042: `v_zlozenie` widzi tylko JPK wysłane na bramkę PRODUKCYJNĄ.
--
-- POWÓD. `jpk_v7m_wysylka.srodowisko`
-- ma domyślnie 'test' (migracja 0006). Widok z migracji 0038 brał wszystkie
-- wiersze, więc próbna wysyłka na bramkę testową MF zdejmowała zaległość JPK_V7M
-- (`uslugi.zaleglosci`) i pokazywała się w rejestrze jako złożenie, choć urząd
-- niczego nie dostał. Dowodem złożenia jest tylko wysyłka 'prod' (reguła twarda 3).
--
-- Widok nie ma zależności (żaden inny widok ani wyzwalacz go nie czyta), więc
-- DROP + CREATE jest bezpieczne; reszta definicji bez zmian względem 0038.

BEGIN;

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
    '' AS entity_id
FROM jpk_v7m_wysylka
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
    '' AS entity_id
FROM proba_wysylki_ksef
WHERE zakonczono_ts IS NOT NULL
  AND wynik IN ('przyjeta', 'wyslana');

COMMIT;
