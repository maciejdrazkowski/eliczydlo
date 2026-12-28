-- Migracja 0523: ekwiwalent za niewykorzystany urlop liczony w godzinach, nie w dniach (art. 154² § 2 KP:
-- dzień urlopu to 8 godzin, a przy stopniu niepełnosprawności 2 lub 3 w miesiącu listy 7 godzin).
--
-- 1. `dni` zmienia się w `godziny`: przy kopiowaniu godziny = dni × norma dobowa. Norma to 7, gdy stopień
--    niepełnosprawności osoby w miesiącu listy to 2 lub 3, inaczej 8. Stopień bierze się z historii statusu
--    (`ubezpieczony_status_historia`) obowiązującej od pierwszego dnia miesiąca listy. Gdy historia jest, ale
--    żaden wpis w tym miesiącu nie obowiązuje, norma to 8. Gdy historii nie ma, stopień bierze się z karty osoby.
-- 2. Kwota, współczynnik i podstawa miesięczna zostają bez zmian (nie przelicza się ich).
--
-- SQLite nie zmienia CHECK przez ALTER, więc tabela jest przebudowywana (ta sama procedura co w 0267).
-- Klucze obce, UNIQUE i wyzwalacz `entity_id` zostają jak w 0267.

BEGIN;

CREATE TABLE ekwiwalent_urlopu_listy_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),

    -- Liczba godzin niewykorzystanego urlopu: najwyżej 999 dni po 8 godzin.
    godziny INTEGER NOT NULL CHECK (godziny BETWEEN 1 AND 7992),

    -- Miesięczna podstawa z § 15-17 rozporządzenia urlopowego, tekst dziesiętny. NULL: wpis sprzed 0267.
    podstawa_miesieczna TEXT CHECK (
        podstawa_miesieczna IS NULL OR (
            podstawa_miesieczna GLOB '[0-9]*.[0-9][0-9]'
            AND podstawa_miesieczna NOT GLOB '*[^0-9.]*'
            AND podstawa_miesieczna NOT GLOB '*.*.*'
        )
    ),

    -- Współczynnik z § 19 ust. 2-3 dla roku listy i wymiaru etatu, dziesięć miejsc po przecinku.
    wspolczynnik TEXT NOT NULL CHECK (
        wspolczynnik GLOB '[0-9]*.[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
        AND wspolczynnik NOT GLOB '*[^0-9.]*'
        AND wspolczynnik NOT GLOB '*.*.*'
        AND CAST(wspolczynnik AS REAL) > 0
    ),

    kwota TEXT NOT NULL CHECK (
        kwota GLOB '[0-9]*.[0-9][0-9]'
        AND kwota NOT GLOB '*[^0-9.]*'
        AND kwota NOT GLOB '*.*.*'
    ),

    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (lista_plac_id, umowa_placowa_id)
);

INSERT INTO ekwiwalent_urlopu_listy_nowa (
    id, lista_plac_id, umowa_placowa_id, godziny, podstawa_miesieczna, wspolczynnik, kwota, utworzono, entity_id
)
SELECT
    e.id,
    e.lista_plac_id,
    e.umowa_placowa_id,
    e.dni * CASE WHEN COALESCE(
        (
            SELECT h.stopien_niepelnosprawnosci
            FROM ubezpieczony_status_historia AS h
            WHERE h.ubezpieczony_id = u.ubezpieczony_id
              AND h.od_dnia <= l.miesiac_naleznosci || '-01'
            ORDER BY h.od_dnia DESC
            LIMIT 1
        ),
        CASE WHEN EXISTS (
            SELECT 1 FROM ubezpieczony_status_historia AS h2 WHERE h2.ubezpieczony_id = u.ubezpieczony_id
        )
            THEN '0'
            ELSE (SELECT k.stopien_niepelnosprawnosci FROM ubezpieczony AS k WHERE k.id = u.ubezpieczony_id)
        END
    ) IN ('2', '3') THEN 7 ELSE 8 END,
    e.podstawa_miesieczna,
    e.wspolczynnik,
    e.kwota,
    e.utworzono,
    e.entity_id
FROM ekwiwalent_urlopu_listy AS e
JOIN lista_plac AS l ON l.id = e.lista_plac_id
JOIN umowa_placowa AS u ON u.id = e.umowa_placowa_id;

-- Licznik AUTOINCREMENT starej tabeli przechodzi na nową przed `DROP TABLE`, bo `DROP` kasuje jej wpis w
-- `sqlite_sequence`. Gdyby usunięto wiersz o najwyższym `id`, nowa tabela po samym INSERT miałaby licznik niższy,
-- więc numer usuniętego ekwiwalentu wróciłby do obiegu.
UPDATE sqlite_sequence
   SET seq = max(seq, coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'ekwiwalent_urlopu_listy'), 0))
 WHERE name = 'ekwiwalent_urlopu_listy_nowa';

INSERT INTO sqlite_sequence (name, seq)
SELECT 'ekwiwalent_urlopu_listy_nowa', seq
  FROM sqlite_sequence
 WHERE name = 'ekwiwalent_urlopu_listy'
   AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'ekwiwalent_urlopu_listy_nowa');

DROP TABLE ekwiwalent_urlopu_listy;

ALTER TABLE ekwiwalent_urlopu_listy_nowa RENAME TO ekwiwalent_urlopu_listy;

CREATE TRIGGER IF NOT EXISTS trg_ekwiwalent_urlopu_listy_entity_id
AFTER INSERT ON ekwiwalent_urlopu_listy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ekwiwalent_urlopu_listy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
