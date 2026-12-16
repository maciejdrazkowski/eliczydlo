-- Migracja 0149: umowa o dzieło (art. 13 pkt 8 ustawy o PIT) i KUP 50% twórcy (art. 22 ust. 9
-- pkt 3) w kartotece umowy.
--
-- POWÓD: CHECK rodzaju i CHECK `kup` z migracji 0073 i 0086 nie znają nowych wartości, a SQLite
-- nie zmienia CHECK w istniejącej tabeli. Tabela idzie więc przez przebudowę: nowa tabela z tymi
-- samymi kolumnami i kluczami obcymi (dzieci wskazują tabelę po nazwie, więc po zmianie nazwy
-- znowu wskazują właściwą), wyzwalacze i indeksy odtworzone na nowo.
--
-- Umowa o dzieło nie ma kodu tytułu ubezpieczeń (nie podlega ZUS) ani zakresu składek. Umowa
-- o dzieło z własnym pracodawcą jest wyjątkiem: usługa odmawia ją przed zapisem, bo baza nie
-- zna tego warunku z innej tabeli.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE umowa_placowa_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('umowa_o_prace', 'umowa_zlecenia', 'powolanie', 'umowa_o_dzielo')),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = trwa. Ta sama zasada co w `okres_ubezpieczenia`.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do),

    -- Tylko powołanie może być nieodpłatne. Umowa o pracę, zlecenie i dzieło są
    -- odpłatne z definicji (reguła w ograniczeniach tabeli niżej).
    wynagradzany INTEGER NOT NULL DEFAULT 1 CHECK (wynagradzany IN (0, 1)),

    -- Kod tytułu: NULL wyłącznie dla powołania bez wynagrodzenia i dla umowy o dzieło
    -- (ta nie podlega ubezpieczeniom). Pozostałe kombinacje rodzaju i kodu są wyliczone
    -- w ograniczeniu tabeli niżej.
    kod_tytulu TEXT
        CHECK (kod_tytulu IS NULL OR kod_tytulu GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'),

    -- Koszty uzyskania przychodu. Która wartość pasuje do rodzaju, pilnuje
    -- usługa z czytelną odmową; baza pilnuje tylko słownika. 'tworca' to 50% przychodu
    -- z praw autorskich, część reszty idzie zwykłym KUP rodzaju umowy.
    kup TEXT NOT NULL CHECK (kup IN ('podstawowe', 'podwyzszone', 'procent20', 'tworca', 'brak')),

    -- PIT-2 (oświadczenie o pierwszym miejscu zatrudnienia): 0 albo 1.
    pit2 INTEGER NOT NULL DEFAULT 0 CHECK (pit2 IN (0, 1)),

    -- PPK. 'uczestniczy' jest w CHECK, żeby odmowa usługi była czytelna,
    -- a nie błędem SQL. Ta wersja obsługuje wyłącznie 'nie_uczestniczy'.
    ppk TEXT NOT NULL DEFAULT 'nie_uczestniczy'
        CHECK (ppk IN ('nie_uczestniczy', 'uczestniczy')),

    -- Oświadczenie o innym tytule (tylko umowa zlecenia): student do 26 lat
    -- albo zbieg z etatem, z datą złożenia. Brak oświadczenia = pełny zakres.
    -- Oba pola są razem: wartość bez daty albo datę bez wartości odrzuca CHECK.
    oswiadczenie_innego_tytulu TEXT
        CHECK (oswiadczenie_innego_tytulu IS NULL
               OR oswiadczenie_innego_tytulu IN ('student_do_26', 'zbieg_z_etatem')),
    oswiadczenie_data TEXT
        CHECK (oswiadczenie_data IS NULL OR date(oswiadczenie_data) IS oswiadczenie_data),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '', zarzad_inny_platnik INTEGER
    CHECK (zarzad_inny_platnik IS NULL
           OR (zarzad_inny_platnik IN (0, 1) AND rodzaj = 'powolanie')), wymiar_etatu TEXT
    CHECK (wymiar_etatu IS NULL
           OR (rodzaj = 'umowa_o_prace' AND wymiar_etatu GLOB '[1-9]*/[1-9]*')),

    CHECK ((oswiadczenie_innego_tytulu IS NULL) = (oswiadczenie_data IS NULL)),
    CHECK (oswiadczenie_innego_tytulu IS NULL OR rodzaj = 'umowa_zlecenia'),
    CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),
    CHECK (rodzaj = 'powolanie' OR wynagradzany = 1),
    -- `IS`, a nie `=`: przy `kod_tytulu` NULL porównanie `=` dawałoby NULL,
    -- a CHECK z NULL przechodzi, czyli umowa o pracę bez kodu by weszła.
    CHECK (
        (rodzaj = 'umowa_o_prace' AND kod_tytulu IS '011000')
     OR (rodzaj = 'umowa_zlecenia' AND kod_tytulu IS '041100')
     OR (rodzaj = 'powolanie' AND wynagradzany = 1 AND kod_tytulu IS '225000')
     OR (rodzaj = 'powolanie' AND wynagradzany = 0 AND kod_tytulu IS NULL)
     OR (rodzaj = 'umowa_o_dzielo' AND wynagradzany = 1 AND kod_tytulu IS NULL)
    ),
    CHECK (rodzaj <> 'umowa_o_dzielo' OR kup IN ('procent20', 'tworca'))
);

INSERT INTO umowa_placowa_nowa (
    id, ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, wynagradzany, kod_tytulu,
    kup, pit2, ppk, oswiadczenie_innego_tytulu, oswiadczenie_data, utworzono_ts, entity_id,
    zarzad_inny_platnik, wymiar_etatu
)
SELECT
    id, ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, wynagradzany, kod_tytulu,
    kup, pit2, ppk, oswiadczenie_innego_tytulu, oswiadczenie_data, utworzono_ts, entity_id,
    zarzad_inny_platnik, wymiar_etatu
FROM umowa_placowa;

DROP TABLE umowa_placowa;
ALTER TABLE umowa_placowa_nowa RENAME TO umowa_placowa;

CREATE INDEX IF NOT EXISTS idx_umowa_placowa_osoba
    ON umowa_placowa (ubezpieczony_id, obowiazuje_od);

CREATE TRIGGER IF NOT EXISTS trg_umowa_placowa_nakladanie_insert
BEFORE INSERT ON umowa_placowa
WHEN EXISTS (
    SELECT 1 FROM umowa_placowa AS u
     WHERE u.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.obowiazuje_od <= COALESCE(u.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= u.obowiazuje_od
       AND NOT (u.rodzaj = 'umowa_o_prace' AND NEW.rodzaj = 'powolanie')
       AND NOT (u.rodzaj = 'powolanie' AND NEW.rodzaj = 'umowa_o_prace')
)
BEGIN
    SELECT RAISE(ABORT,
        'Umowa nachodzi na inną umowę tej osoby u tego płatnika. Zakończ poprzednią umowę datą, zanim wpiszesz następną.');
END;

CREATE TRIGGER IF NOT EXISTS trg_umowa_placowa_nakladanie_update
BEFORE UPDATE OF ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do ON umowa_placowa
WHEN EXISTS (
    SELECT 1 FROM umowa_placowa AS u
     WHERE u.id <> NEW.id
       AND u.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.obowiazuje_od <= COALESCE(u.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= u.obowiazuje_od
       AND NOT (u.rodzaj = 'umowa_o_prace' AND NEW.rodzaj = 'powolanie')
       AND NOT (u.rodzaj = 'powolanie' AND NEW.rodzaj = 'umowa_o_prace')
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniona umowa nachodzi na inną umowę tej osoby. Zakończ sąsiednią umowę, zanim rozszerzysz tę.');
END;

CREATE TRIGGER IF NOT EXISTS trg_umowa_placowa_entity_id
AFTER INSERT ON umowa_placowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE umowa_placowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
