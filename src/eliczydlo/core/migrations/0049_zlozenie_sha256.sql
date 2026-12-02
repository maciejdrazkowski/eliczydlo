-- Migracja 0049: SHA-256 pliku złożonego dokumentu w rejestrze złożeń.
--
-- `zlozenie.sha256_pliku` to skrót pliku, który program wygenerował (XML
-- zeznania PIT-36L, plik KEDU DRA) i który właściciel złożył. Program liczy
-- go sam z pliku wskazanego przy odnotowaniu (`zlozenia dodaj
-- --plik-zlozony`), nigdy nie przyjmuje skrótu od człowieka. Skrót dowodzi
-- zgodności pliku z tym, co program wygenerował; nie dowodzi, co ePłatnik
-- czy e-Deklaracje wysłały po imporcie, i nie zastępuje identyfikatora
-- dokumentu ani UPO. NULL = złożono bez pliku z programu (np. przepisano z
-- wydruku) albo nie podano pliku.
--
-- Zapis małymi literami szesnastkowymi, 64 znaki: `GLOB` rozróżnia wielkość
-- liter, więc wielka litera i znak spoza `0-9a-f` są odrzucane.
--
-- Nie `uwagi`: to wolny tekst właściciela i miejsce na kod odrzucenia, a
-- skrótu w tekście nie da się sprawdzić CHECK-iem ani porównać.
--
-- Widok `v_zlozenie` nie ma zależności, więc DROP + CREATE jest bezpieczne
-- (wzór 0042). Gałęzie JPK i KSeF dostają `NULL AS sha256_pliku`: tory
-- wysyłki programu mają własne potwierdzenia, a skrót pliku zapisuje tylko
-- rejestr złożeń.

BEGIN;

ALTER TABLE zlozenie ADD COLUMN sha256_pliku TEXT
    CHECK (sha256_pliku IS NULL
           OR (length(sha256_pliku) = 64
               AND sha256_pliku NOT GLOB '*[^0-9a-f]*'));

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
