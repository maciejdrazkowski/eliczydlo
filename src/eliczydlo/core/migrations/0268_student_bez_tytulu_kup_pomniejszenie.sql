-- Migracja 0268: student do 26 lat na zleceniu bez kodu tytułu oraz KUP i pomniejszenie zapisane przy
-- pozycji dla kilku list tej samej osoby w miesiącu wypłaty.
--
-- POWÓD. Student do 26 lat na zleceniu nie podlega ubezpieczeniom (art. 6 ust. 4 ustawy o systemie
-- ubezpieczeń społecznych), a zdrowotne z art. 66 ust. 1 pkt 1 lit. e ustawy o świadczeniach wymaga
-- warunków do ubezpieczeń społecznych. Migracja 0073 wymuszała dla każdej umowy zlecenia kod 041100,
-- więc student dostawał zakres ('zdrowotne',) i 9 % składki, a bez kodu nie dało się go zapisać.
--
-- ZMIANA 1. `umowa_placowa` idzie przez przebudowę (CHECK kodu nie da się zmienić w istniejącej tabeli).
-- Nowa tabela ma wszystkie kolumny poprzedniej: z 0073, 0086, 0104, 0149 (przebudowa), 0150, 0156 i 0219.
-- 0149 zgubiła `ppk_rezygnacja` i 0156 ją przywróciła, więc lista kolumn tu jest pełna. Wiersze kopiowane
-- są z wymienionymi kolumnami, bez zmiany wartości. Wyzwalacze i indeks są odtworzone jak w 0149.
-- Dzieci (`zakres_skladek_umowy`, `pozycja_listy_plac`, ...) wskazują tabelę po nazwie, więc po zmianie
-- nazwy znów wskazują właściwą tabelę; klucze obce są na czas przebudowy wyłączone.
--
-- ZMIANA 2. Dane istniejących studentów: kod tytułu pusty, zakres pusty (bez wierszy w
-- `zakres_skladek_umowy`). Zatwierdzone pozycje zachowują swój zapisany kod i kwoty, bo mają własne kopie
-- (`pozycja_listy_plac.kod_tytulu`, kwoty). Złożone deklaracje DRA i RCA nie zmieniają się.
--
-- ZMIANA 3. Dwie kolumny przy pozycji: `kup_staly` (stały KUP tej pozycji, art. 22 ust. 2 pkt 1 i 3 ustawy o PIT)
-- i `pomniejszenie_pit2` (pomniejszenie zaliczki z art. 31b ust. 1 zużyte w tej pozycji). Kolejne listy tej
-- samej osoby w miesiącu wypłaty odejmują je od miesięcznej kwoty. NULL to pozycja sprzed tej migracji:
-- nie ma zapisanego wykorzystania, więc usługa odmawia nowej listy w tym miesiącu zamiast zgadywać.
-- Pozycje zatwierdzonych list nie są przeliczane.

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

    -- Kod tytułu: NULL dla nieodpłatnego powołania, umowy o dzieło i zlecenia studenta do 26 lat
    -- (te osoby nie podlegają ubezpieczeniom u tego płatnika). Pozostałe kombinacje rodzaju i kodu
    -- są wyliczone w ograniczeniu tabeli niżej.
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
    entity_id TEXT NOT NULL DEFAULT '',
    zarzad_inny_platnik INTEGER
        CHECK (zarzad_inny_platnik IS NULL
               OR (zarzad_inny_platnik IN (0, 1) AND rodzaj = 'powolanie')),
    wymiar_etatu TEXT
        CHECK (wymiar_etatu IS NULL
               OR (rodzaj = 'umowa_o_prace' AND wymiar_etatu GLOB '[1-9]*/[1-9]*')),

    -- Wpłata przy kilku płatnikach i wniosek o niepobieranie zaliczek, tak jak w 0150.
    pit2_platnikow INTEGER NOT NULL DEFAULT 1
        CHECK (pit2_platnikow IN (1, 2, 3)),
    wniosek_31c INTEGER NOT NULL DEFAULT 0
        CHECK (wniosek_31c IN (0, 1)),

    -- Deklaracja rezygnacji z PPK (art. 23 ust. 2 ustawy o PPK), tak jak w 0156.
    ppk_rezygnacja TEXT
        CHECK (ppk_rezygnacja IS NULL
               OR (ppk = 'nie_uczestniczy' AND date(ppk_rezygnacja) IS ppk_rezygnacja)),

    -- Dzieło na rzecz własnego pracodawcy (art. 8 ust. 2a), tak jak w 0219.
    dzielo_na_rzecz_pracodawcy INTEGER
        CHECK (dzielo_na_rzecz_pracodawcy IS NULL
               OR (dzielo_na_rzecz_pracodawcy IN (0, 1) AND rodzaj = 'umowa_o_dzielo')),

    CHECK ((oswiadczenie_innego_tytulu IS NULL) = (oswiadczenie_data IS NULL)),
    CHECK (oswiadczenie_innego_tytulu IS NULL OR rodzaj = 'umowa_zlecenia'),
    CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od),
    CHECK (rodzaj = 'powolanie' OR wynagradzany = 1),
    -- `IS`, a nie `=`: przy `kod_tytulu` albo oświadczeniu NULL porównanie `=` dawałoby NULL,
    -- a CHECK z NULL przechodzi, czyli umowa bez kodu (albo zlecenie bez oświadczenia) by weszła.
    CHECK (
        (rodzaj = 'umowa_o_prace' AND kod_tytulu IS '011000')
     OR (rodzaj = 'umowa_zlecenia' AND oswiadczenie_innego_tytulu IS NOT 'student_do_26' AND kod_tytulu IS '041100')
     OR (rodzaj = 'umowa_zlecenia' AND oswiadczenie_innego_tytulu IS 'student_do_26' AND kod_tytulu IS NULL)
     OR (rodzaj = 'powolanie' AND wynagradzany = 1 AND kod_tytulu IS '225000')
     OR (rodzaj = 'powolanie' AND wynagradzany = 0 AND kod_tytulu IS NULL)
     OR (rodzaj = 'umowa_o_dzielo' AND wynagradzany = 1 AND kod_tytulu IS NULL)
    ),
    CHECK (rodzaj <> 'umowa_o_dzielo' OR kup IN ('procent20', 'tworca'))
);

INSERT INTO umowa_placowa_nowa (
    id, ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, wynagradzany, kod_tytulu,
    kup, pit2, ppk, oswiadczenie_innego_tytulu, oswiadczenie_data, utworzono_ts, entity_id,
    zarzad_inny_platnik, wymiar_etatu, pit2_platnikow, wniosek_31c, ppk_rezygnacja,
    dzielo_na_rzecz_pracodawcy
)
SELECT
    id, ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, wynagradzany,
    CASE WHEN rodzaj = 'umowa_zlecenia' AND oswiadczenie_innego_tytulu = 'student_do_26' THEN NULL
         ELSE kod_tytulu END,
    kup, pit2, ppk, oswiadczenie_innego_tytulu, oswiadczenie_data, utworzono_ts, entity_id,
    zarzad_inny_platnik, wymiar_etatu, pit2_platnikow, wniosek_31c, ppk_rezygnacja,
    dzielo_na_rzecz_pracodawcy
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

-- Dane sprzed migracji: zakres składek studenta do 26 lat na zleceniu znika (kod tytułu jest już pusty w kopii).
DELETE FROM zakres_skladek_umowy
 WHERE umowa_placowa_id IN (
    SELECT id FROM umowa_placowa
     WHERE rodzaj = 'umowa_zlecenia' AND oswiadczenie_innego_tytulu = 'student_do_26'
 );

-- Kwoty w tekście, jak wszystkie kwoty pozycji: NULL tylko w pozycjach sprzed tej migracji.
ALTER TABLE pozycja_listy_plac ADD COLUMN kup_staly TEXT
    CHECK (kup_staly IS NULL OR (kup_staly <> '' AND kup_staly NOT GLOB '*[^0-9.]*'));

ALTER TABLE pozycja_listy_plac ADD COLUMN pomniejszenie_pit2 TEXT
    CHECK (pomniejszenie_pit2 IS NULL
           OR (pomniejszenie_pit2 <> '' AND pomniejszenie_pit2 NOT GLOB '*[^0-9.]*'));

COMMIT;

PRAGMA foreign_keys = ON;
