-- Migracja 0483: dwie rzeczy dla należności z zeznania rocznego (art. 45 ust. 4 pkt 1 ustawy o PIT, art. 53a OP).
--
-- 1. `zeznanie_pit_plik.zaliczki_nie_przez_podatnika` (TEXT, grosze jak `zobowiazanie`): suma zaliczek pobranych
--    przez płatników z PIT-11 podatnika i zaliczki małżonka we wspólnym rozliczeniu. Zobowiązanie w pliku to podatek
--    z zeznania (P_306 obojga małżonków), więc należność z pliku musi odjąć te zaliczki, których podatnik nie wpłacał.
--    Wiersze sprzed migracji mają NULL: program nie zna z nich tej sumy i zgłasza to zamiast liczyć kwotę.
--
-- 2. `wplata.rodzaj` dopuszcza `odsetki_zaliczek_pit`: odsetki za zwłokę od zaliczek PIT niezapłaconych w terminie,
--    wpłacane po złożeniu zeznania (art. 55 § 1 OP: odsetki wpłaca się bez wezwania). Ta wpłata nie wchodzi do
--    zeznania ani do sumy zaliczek PIT, więc `_zeznanie_obejmujace_wplate` jej nie blokuje. Zwykła wpłata zaliczki po
--    złożeniu zeznania odmawia, a bez tego rodzaju nie było drogi zapisu odsetek.
--
-- Tabela `wplata` jest przebudowywana od zera, tak jak w 0284, bo SQLite nie zmienia CHECK-u. Definicja
-- zawiera wszystko, co dodały późniejsze migracje: kolumnę `okres_obrotowy_id` (0287), indeks
-- `uq_wplata_wyciag_pozycja_rodzaj_okres` (0422, zastąpił `uq_wplata_wyciag_pozycja` z 0284) i indeksy z 0284.
-- Istniejące wpłaty przechodzą z tymi samymi `id` i kolumnami.

PRAGMA foreign_keys = OFF;

BEGIN;

ALTER TABLE zeznanie_pit_plik ADD COLUMN zaliczki_nie_przez_podatnika TEXT;

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'skladka_zdrowotna', 'zaliczka_pit', 'vat', 'zaliczka_cit',
        'skladki_zus_platnika', 'zaliczka_pit4', 'doplata_z_zeznania',
        'skladki_spoleczne_wlasciciela', 'zaliczka_ryczaltu', 'zaliczka_pit8ar',
        'odsetki_zaliczek_pit'
    )),
    data_wplaty TEXT NOT NULL CHECK (length(data_wplaty) = 10),
    okres TEXT NOT NULL CHECK (length(okres) = 7),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    -- migracja 0016 — znacznik podmiotu.
    entity_id TEXT NOT NULL DEFAULT '',
    -- migracja 0026 — wiązanie z pozycją wyciągu bankowego i jego pewność.
    wyciag_pozycja_id INTEGER REFERENCES wyciag_pozycja (id),
    pewnosc_uzgodnienia TEXT
        CHECK (
            (wyciag_pozycja_id IS NULL AND pewnosc_uzgodnienia IS NULL)
            OR (wyciag_pozycja_id IS NOT NULL
                AND pewnosc_uzgodnienia IS NOT NULL
                AND pewnosc_uzgodnienia IN ('pewne', 'niepewne'))
        ),
    -- migracja 0045 — potwierdzenie przelewu.
    dokument_id INTEGER REFERENCES dokument (id),
    -- migracja 0084 — wiązanie z księgą: dekret zapłaty (spółka) albo wpis KPiR
    -- kol. 15 (JDG). Najwyżej jedno z dwóch.
    dekret_id INTEGER REFERENCES dekret (id),
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    -- migracja 0287 — okres obrotowy zaliczki CIT.
    okres_obrotowy_id INTEGER REFERENCES okres_obrotowy (id)
        CHECK (okres_obrotowy_id IS NULL OR rodzaj = 'zaliczka_cit'),
    -- Warunek całej tabeli stoi po wszystkich kolumnach: SQLite nie przyjmuje kolumny po nim.
    CHECK (dekret_id IS NULL OR kpir_wpis_id IS NULL)
);

INSERT INTO wplata_nowa (
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id,
    dekret_id, kpir_wpis_id, okres_obrotowy_id
)
SELECT
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id,
    dekret_id, kpir_wpis_id, okres_obrotowy_id
FROM wplata;

DROP TABLE wplata;
ALTER TABLE wplata_nowa RENAME TO wplata;

CREATE INDEX idx_wplata_rodzaj_data ON wplata (rodzaj, data_wplaty);
CREATE INDEX idx_wplata_rodzaj_okres ON wplata (rodzaj, okres);

CREATE UNIQUE INDEX uq_wplata_wyciag_pozycja_rodzaj_okres
    ON wplata (wyciag_pozycja_id, rodzaj, okres)
    WHERE wyciag_pozycja_id IS NOT NULL;

CREATE INDEX idx_wplata_dokument
    ON wplata (dokument_id) WHERE dokument_id IS NOT NULL;

CREATE TRIGGER trg_wplata_entity_id
AFTER INSERT ON wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
