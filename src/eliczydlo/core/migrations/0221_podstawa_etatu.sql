-- Podstawa emerytalna i rentowa z etatu w czasie (art. 9 ust. 1a ustawy o systemie
-- ubezpieczeń społecznych). Kwota idzie za miesiącem i zmienia się z minimalnym
-- wynagrodzeniem, a okres ubezpieczenia tej zmiany nie niesie: okres trwa, a podstawa
-- z etatu w kolejnych latach jest inna. Dlatego okno wiąże osobę z miesiącami
-- (RRRR-MM), a nie z datami okresu.
CREATE TABLE IF NOT EXISTS podstawa_etatu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),

    -- Pierwszy miesiąc okna. Format RRRR-MM, miesiąc od 01 do 12.
    miesiac_od TEXT NOT NULL
        CHECK (miesiac_od GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]')
        CHECK (date(miesiac_od || '-01') IS miesiac_od || '-01'),

    -- Ostatni miesiąc okna włącznie. NULL = okno trwa (bez końca).
    miesiac_do TEXT
        CHECK (miesiac_do IS NULL OR miesiac_do GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]')
        CHECK (miesiac_do IS NULL OR date(miesiac_do || '-01') IS miesiac_do || '-01')
        CHECK (miesiac_do IS NULL OR miesiac_do >= miesiac_od),

    -- Kwota za miesiąc, napis dziesiętny z dwoma miejscami (konwencja kwot programu).
    kwota TEXT NOT NULL CHECK (kwota GLOB '[0-9]*[0-9].[0-9][0-9]'),

    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_podstawa_etatu_osoba
    ON podstawa_etatu (ubezpieczony_id, miesiac_od);

-- Jeden miesiąc ma jedną podstawę: dwa okna jednej osoby nie mogą dzielić miesiąca,
-- bo zbieg liczyłby składki z dwóch kwot naraz.
CREATE TRIGGER IF NOT EXISTS trg_podstawa_etatu_nakladanie_insert
BEFORE INSERT ON podstawa_etatu
WHEN EXISTS (
    SELECT 1 FROM podstawa_etatu AS p
     WHERE p.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.miesiac_od <= COALESCE(p.miesiac_do, '9999-12')
       AND COALESCE(NEW.miesiac_do, '9999-12') >= p.miesiac_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Okno podstawy z etatu nachodzi na inne okno tej osoby. Zamknij poprzednie okno miesiącem wcześniej niż nowe.');
END;

CREATE TRIGGER IF NOT EXISTS trg_podstawa_etatu_nakladanie_update
BEFORE UPDATE OF ubezpieczony_id, miesiac_od, miesiac_do ON podstawa_etatu
WHEN EXISTS (
    SELECT 1 FROM podstawa_etatu AS p
     WHERE p.id <> NEW.id
       AND p.ubezpieczony_id = NEW.ubezpieczony_id
       AND NEW.miesiac_od <= COALESCE(p.miesiac_do, '9999-12')
       AND COALESCE(NEW.miesiac_do, '9999-12') >= p.miesiac_od
)
BEGIN
    SELECT RAISE(ABORT,
        'Zmienione okno podstawy z etatu nachodzi na inne okno tej osoby.');
END;

CREATE TRIGGER IF NOT EXISTS trg_podstawa_etatu_entity_id
AFTER INSERT ON podstawa_etatu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE podstawa_etatu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Przeniesienie wartości z okresów. Okres z podstawą daje okno od miesiąca początku
-- do miesiąca końca (NULL, gdy okres otwarty). Miesiąc, w którym jeden okres się kończy,
-- a następny zaczyna, ma dwie podstawy tylko wtedy, gdy kwoty są różne. Program
-- wtedy nie wie, którą wziąć, więc ten miesiąc nie dostaje okna i zbieg za ten miesiąc
-- odmawia z poleceniem. Przy tej samej kwocie miesiąc zostaje w pierwszym oknie.
WITH wejscie AS (
    SELECT o.ubezpieczony_id,
           substr(o.obowiazuje_od, 1, 7) AS od_m,
           substr(o.obowiazuje_do, 1, 7) AS do_m,
           o.podstawa_er_z_etatu AS kwota,
           LAG(substr(o.obowiazuje_do, 1, 7)) OVER okno AS poprz_do_m,
           LEAD(substr(o.obowiazuje_od, 1, 7)) OVER okno AS nast_od_m,
           LEAD(o.podstawa_er_z_etatu) OVER okno AS nast_kwota
      FROM okres_ubezpieczenia AS o
     WHERE o.podstawa_er_z_etatu IS NOT NULL
    WINDOW okno AS (PARTITION BY o.ubezpieczony_id ORDER BY o.obowiazuje_od)
),
okna AS (
    SELECT ubezpieczony_id,
           kwota,
           CASE WHEN poprz_do_m = od_m
                THEN strftime('%Y-%m', od_m || '-01', '+1 month')
                ELSE od_m
           END AS od_okna,
           CASE WHEN do_m IS NULL THEN NULL
                WHEN nast_od_m = do_m AND nast_kwota <> kwota
                THEN strftime('%Y-%m', do_m || '-01', '-1 month')
                ELSE do_m
           END AS do_okna
      FROM wejscie
)
INSERT INTO podstawa_etatu (ubezpieczony_id, miesiac_od, miesiac_do, kwota)
SELECT ubezpieczony_id, od_okna, do_okna, kwota
  FROM okna
 WHERE do_okna IS NULL OR do_okna >= od_okna
 ORDER BY ubezpieczony_id, od_okna;
