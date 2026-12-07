-- Migracja 0073: kartoteka umów płacowych i stopy wypadkowej płatnika.
--
-- Osoba zgłaszana przez płatnika (pracownik, zleceniobiorca, członek zarządu
-- z powołania) jest wierszem `ubezpieczony` z rolą 'pracownik'. Jej tytuł
-- ubezpieczenia NIE trafia do `okres_ubezpieczenia`: tamta tabela ma CHECK
-- `podstawa_zdrowotnej` bez wartości dla wynagrodzenia z umowy, a jeden
-- okres na osobę nie pomieściłby dwóch umów. Tytuł żyje tu, w
-- `umowa_placowa`, z dziećmi `zakres_skladek_umowy`.
--
-- Wiersz `okres_ubezpieczenia` zostaje dla tytułów WŁASNYCH właściciela
-- (prowadzący działalność), więc jedna osoba nie ma tytułu w obu tabelach
-- naraz: usługa odmawia zapisu umowy dla PESEL-u należącego do właściciela.
--
-- Kod tytułu w postaci KANONICZNEJ (sześć cyfr, bez spacji), tak jak w
-- `okres_ubezpieczenia.kod_tytulu`. Każdy rodzaj umowy ma jeden kod w tej
-- wersji (sufiks '00'): kody z innym sufiksem (prawo do emerytury, stopień
-- niepełnosprawności) są odmową usługi, a nie zgadywaniem.
--
-- Umowy jednej osoby u tego płatnika NIE mogą się nakładać, z jednym
-- wyjątkiem: pracownik może być jednocześnie członkiem zarządu z
-- wynagrodzeniem (kod 22 50), więc para umowa o pracę + powołanie nachodzi.
-- Wyzwalacz liczy nakładanie jak dla `okres_ubezpieczenia` (0026), z tym
-- wyjątkiem. Odmowa pracownika z zleceniem (art. 8 ust. 2a u.s.u.s.) jest w
-- usłudze z czytelnym komunikatem; baza pilnuje tylko, że inne pary nie
-- obowiązują w tym samym dniu.
--
-- Uwaga składni: ograniczenia tabelowe (`CHECK (...)` bez nazwy kolumny)
-- stoją po wszystkich definicjach kolumn, bo SQLite nie przyjmuje kolumny
-- po ograniczeniu tabelowym.

BEGIN;

CREATE TABLE IF NOT EXISTS umowa_placowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('umowa_o_prace', 'umowa_zlecenia', 'powolanie')),

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),

    -- NULL = trwa. Ta sama zasada co w `okres_ubezpieczenia`.
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do),

    -- Tylko powołanie może być nieodpłatne. Umowa o pracę i zlecenie są
    -- odpłatne z definicji (reguła w ograniczeniach tabeli niżej).
    wynagradzany INTEGER NOT NULL DEFAULT 1 CHECK (wynagradzany IN (0, 1)),

    -- Kod tytułu: NULL wyłącznie dla powołania bez wynagrodzenia (taka osoba
    -- nie podlega składkom u tego płatnika i nie ma zakresu). Pozostałe
    -- kombinacje rodzaju i kodu są wyliczone w ograniczeniu tabeli niżej.
    kod_tytulu TEXT
        CHECK (kod_tytulu IS NULL OR kod_tytulu GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'),

    -- Koszty uzyskania przychodu. Która wartość pasuje do rodzaju, pilnuje
    -- usługa z czytelną odmową; baza pilnuje tylko słownika.
    kup TEXT NOT NULL CHECK (kup IN ('podstawowe', 'podwyzszone', 'procent20', 'brak')),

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
    )
);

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

-- Zakres składek jako wiersze, tak jak w `zakres_skladek_okresu` (0026):
-- o tym, czy osoba podlega chorobowemu, decyduje konkretna pozycja, nie
-- napis. Zestaw wierszy dla rodzaju umowy pilnuje usługa (pracownik:
-- wszystkie pięć, zlecenie: cztery obowiązkowe i chorobowe wedle
-- oświadczenia, powołanie z wynagrodzeniem: tylko zdrowotne).
CREATE TABLE IF NOT EXISTS zakres_skladek_umowy (
    umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
    skladka TEXT NOT NULL CHECK (skladka IN (
        'emerytalne', 'rentowe', 'wypadkowe', 'chorobowe', 'zdrowotne'
    )),
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (umowa_placowa_id, skladka)
);

CREATE TRIGGER IF NOT EXISTS trg_zakres_skladek_umowy_entity_id
AFTER INSERT ON zakres_skladek_umowy
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zakres_skladek_umowy
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Stopa wypadkowa płatnika. Jedna stopa obowiązuje płatnika w danym dniu,
-- więc okresy nie mogą się nakładać (wyzwalacz poniżej). Stopa jest TEKSTEM
-- z liczbą dziesiętną (procent), jak kwoty w całym programie: bez błędu
-- zaokrąglenia binarnego. `podstawa` to źródło wpisanej stopy (informacja
-- ZUS albo przepis); pusta podstawa to odmowa, bo stopa bez źródła to
-- twierdzenie bez pokrycia, a składka na nim wychodzi w DRA.
CREATE TABLE IF NOT EXISTS stopa_wypadkowa_platnika (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    obowiazuje_od TEXT NOT NULL CHECK (date(obowiazuje_od) IS obowiazuje_od),
    obowiazuje_do TEXT
        CHECK (obowiazuje_do IS NULL OR date(obowiazuje_do) IS obowiazuje_do),

    stopa TEXT NOT NULL
        CHECK (stopa <> '' AND stopa NOT GLOB '*[^0-9.]*'),

    podstawa TEXT NOT NULL CHECK (trim(podstawa) <> ''),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',

    CHECK (obowiazuje_do IS NULL OR obowiazuje_do >= obowiazuje_od)
);

CREATE TRIGGER IF NOT EXISTS trg_stopa_wypadkowa_nakladanie_insert
BEFORE INSERT ON stopa_wypadkowa_platnika
WHEN EXISTS (
    SELECT 1 FROM stopa_wypadkowa_platnika AS s
     WHERE NEW.obowiazuje_od <= COALESCE(s.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= s.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Stopa wypadkowa nachodzi na inną stopę. Zakończ poprzedni okres datą, zanim wpiszesz następny.');
END;

CREATE TRIGGER IF NOT EXISTS trg_stopa_wypadkowa_nakladanie_update
BEFORE UPDATE OF obowiazuje_od, obowiazuje_do ON stopa_wypadkowa_platnika
WHEN EXISTS (
    SELECT 1 FROM stopa_wypadkowa_platnika AS s
     WHERE s.id <> NEW.id
       AND NEW.obowiazuje_od <= COALESCE(s.obowiazuje_do, '9999-12-31')
       AND COALESCE(NEW.obowiazuje_do, '9999-12-31') >= s.obowiazuje_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmieniony okres stopy wypadkowej nachodzi na inny okres. Zakończ sąsiedni okres, zanim rozszerzysz ten.');
END;

CREATE TRIGGER IF NOT EXISTS trg_stopa_wypadkowa_entity_id
AFTER INSERT ON stopa_wypadkowa_platnika
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE stopa_wypadkowa_platnika
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
