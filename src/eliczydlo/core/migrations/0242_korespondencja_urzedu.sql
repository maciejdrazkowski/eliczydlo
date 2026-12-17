-- Rejestry korespondencji z organem (Ordynacja podatkowa): pełnomocnictwa, interpretacje
-- indywidualne, pisma z terminami i informacje MDR. Program nie zna tych zdarzeń sam, więc
-- wpis robi człowiek. Daty końca i doręczenia liczy `podatki.ordynacja_terminy` z tych pól.

CREATE TABLE IF NOT EXISTS pelnomocnictwo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('ogolne', 'szczegolne', 'ksef')),
    pelnomocnik TEXT NOT NULL CHECK (length(trim(pelnomocnik)) > 0),
    zakres TEXT NOT NULL CHECK (length(trim(zakres)) > 0),
    data_od TEXT NOT NULL CHECK (length(data_od) = 10),
    data_do TEXT CHECK (data_do IS NULL OR length(data_do) = 10),
    data_odwolania TEXT CHECK (data_odwolania IS NULL OR length(data_odwolania) = 10),
    numer_crpo TEXT,
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (data_do IS NULL OR data_do >= data_od),
    CHECK (data_odwolania IS NULL OR data_odwolania >= data_od)
);

CREATE TRIGGER IF NOT EXISTS trg_pelnomocnictwo_entity_id
AFTER INSERT ON pelnomocnictwo
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pelnomocnictwo
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS interpretacja_indywidualna (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    znak TEXT NOT NULL CHECK (length(trim(znak)) > 0),
    zakres TEXT NOT NULL CHECK (length(trim(zakres)) > 0),
    data_zlozenia TEXT NOT NULL CHECK (length(data_zlozenia) = 10),
    dni_wylaczone INTEGER NOT NULL DEFAULT 0 CHECK (dni_wylaczone >= 0),
    -- Dla doręczenia elektronicznego to data dowodu wysłania (art. 14d § 2 Ordynacji).
    data_doreczenia TEXT CHECK (data_doreczenia IS NULL OR length(data_doreczenia) = 10),
    data_zmiany TEXT CHECK (data_zmiany IS NULL OR length(data_zmiany) = 10),
    rozliczenie TEXT CHECK (rozliczenie IS NULL OR rozliczenie IN ('roczne', 'kwartalne', 'miesieczne')),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (data_doreczenia IS NULL OR data_doreczenia >= data_zlozenia),
    CHECK ((data_zmiany IS NULL) = (rozliczenie IS NULL)),
    CHECK (data_zmiany IS NULL OR data_doreczenia IS NOT NULL),
    CHECK (data_zmiany IS NULL OR data_zmiany >= data_doreczenia)
);

CREATE TRIGGER IF NOT EXISTS trg_interpretacja_indywidualna_entity_id
AFTER INSERT ON interpretacja_indywidualna
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE interpretacja_indywidualna
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS pismo_organu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kierunek TEXT NOT NULL CHECK (kierunek IN ('od_organu', 'do_organu')),
    organ TEXT NOT NULL CHECK (length(trim(organ)) > 0),
    znak TEXT NOT NULL CHECK (length(trim(znak)) > 0),
    sposob TEXT NOT NULL CHECK (sposob IN ('bezposrednio', 'awizo', 'e_doreczenie', 'e_us', 'placowka')),
    -- od_organu: data doręczenia bezpośredniego, pierwsze awizo, wpłynięcie albo umieszczenie w e-US.
    -- do_organu: data nadania w placówce albo wysłania elektronicznego.
    data_zdarzenia TEXT NOT NULL CHECK (length(data_zdarzenia) = 10),
    data_odebrania TEXT CHECK (data_odebrania IS NULL OR length(data_odebrania) = 10),
    dowod_otrzymania TEXT CHECK (dowod_otrzymania IS NULL OR length(dowod_otrzymania) = 10),
    termin_rodzaj TEXT CHECK (termin_rodzaj IS NULL OR termin_rodzaj IN ('dni', 'miesiace')),
    termin_liczba INTEGER CHECK (termin_liczba IS NULL OR termin_liczba > 0),
    odpowiedz_na INTEGER REFERENCES pismo_organu (id),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((termin_rodzaj IS NULL) = (termin_liczba IS NULL)),
    CHECK (
        (kierunek = 'od_organu' AND sposob IN ('bezposrednio', 'awizo', 'e_doreczenie', 'e_us')
            AND odpowiedz_na IS NULL AND dowod_otrzymania IS NULL)
        OR
        (kierunek = 'do_organu' AND sposob IN ('placowka', 'e_doreczenie')
            AND termin_rodzaj IS NULL AND odpowiedz_na IS NOT NULL AND data_odebrania IS NULL)
    ),
    CHECK (data_odebrania IS NULL OR (kierunek = 'od_organu' AND sposob IN ('awizo', 'e_doreczenie', 'e_us'))),
    CHECK (dowod_otrzymania IS NULL OR (sposob = 'e_doreczenie' AND kierunek = 'do_organu'))
);

CREATE TRIGGER IF NOT EXISTS trg_pismo_organu_entity_id
AFTER INSERT ON pismo_organu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pismo_organu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TABLE IF NOT EXISTS mdr_informacja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- schemat: MDR-1 (art. 86b i 86c Ordynacji); stosowanie: MDR-3 (art. 86j).
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('schemat', 'stosowanie')),
    rola TEXT CHECK (rola IS NULL OR rola IN ('promotor', 'korzystajacy')),
    -- Korzystający przekazuje informację, gdy zachodzi jeden z warunków art. 86c § 1 pkt 1-3.
    podstawa TEXT CHECK (podstawa IS NULL OR podstawa IN (
        'promotor_nie_wystepuje', 'nie_poinformowany', 'poinformowany_o_obowiazku')),
    -- Najwcześniejsze zdarzenie z art. 86b § 1 pkt 1 i 2 albo art. 86c § 1.
    data_zdarzenia TEXT CHECK (data_zdarzenia IS NULL OR length(data_zdarzenia) = 10),
    rok INTEGER CHECK (rok IS NULL OR rok BETWEEN 2000 AND 2100),
    nsp TEXT CHECK (nsp IS NULL OR length(trim(nsp)) > 0),
    -- Kwota korzyści w złotych jako tekst z przecinkiem albo kropką; NULL, gdy korzyści nie było.
    korzysc TEXT,
    przekazano TEXT CHECK (przekazano IS NULL OR length(przekazano) = 10),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (rodzaj = 'schemat' AND rola IS NOT NULL AND data_zdarzenia IS NOT NULL AND rok IS NULL
            AND nsp IS NULL AND korzysc IS NULL
            AND ((rola = 'korzystajacy') = (podstawa IS NOT NULL)))
        OR
        (rodzaj = 'stosowanie' AND rola IS NULL AND podstawa IS NULL AND data_zdarzenia IS NULL
            AND rok IS NOT NULL AND nsp IS NOT NULL)
    )
);

CREATE TRIGGER IF NOT EXISTS trg_mdr_informacja_entity_id
AFTER INSERT ON mdr_informacja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE mdr_informacja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
