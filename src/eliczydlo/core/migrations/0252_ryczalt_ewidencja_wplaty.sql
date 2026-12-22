-- Migracja 0252: ewidencja ryczałtu i rodzaj wpłaty ryczałtu.
--
-- Cecha najmu prywatnego (art. 6 ust. 1a ustawy o zryczałtowanym podatku
-- dochodowym). Punkt 4 art. 12 ust. 1 obejmuje zarówno najem prywatny, jak
-- i działalność (lit. b-g), a od tego zależą odliczenie składki zdrowotnej
-- (art. 11 ust. 1a), próg składki zdrowotnej (art. 81 ust. 2e i 2f ustawy o
-- świadczeniach) i odmowa PIT-28. Numer punktu tego nie rozstrzyga, więc
-- cecha jest osobną kolumną.
--
-- NULL znaczy „nieustalone” tylko dla wpisów punktu 4 sprzed tej migracji.
-- Migracja nie zgaduje ich cechy: program odmawia liczenia, dopóki
-- właściciel jej nie ustali (`ryczalt przychod najem-ustaw`). Dla pozostałych
-- punktów NULL znaczy „nie dotyczy”.
--
-- `wplata.rodzaj` dopuszcza `zaliczka_ryczaltu` (zaliczka na podatek ryczałtowy,
-- art. 21 ust. 1 i 1a ustawy o zryczałtowanym podatku dochodowym). PIT-28 pokazuje
-- w poz. 236 wyłącznie wpłaty tego rodzaju, a nie zaliczki wyliczone przez program.
--
-- Tabela `wplata` jest przebudowywana, bo CHECK na `rodzaj` jest zaszyty w
-- definicji. Odtwarzane są wszystkie indeksy i wyzwalacze, bo `DROP TABLE`
-- zabiera je razem z tabelą. Definicja pochodzi z migracji 0135, która jest
-- ostatnią przebudową tej tabeli.

-- `PRAGMA foreign_keys` działa tylko poza transakcją, więc stoi przed `BEGIN`.
-- Dodanie kolumny jest w tej samej transakcji co przebudowa `wplata`: gdy przebudowa
-- się nie uda, kolumna też się cofa i nie zostaje bez wpisu w `schema_migrations`.
PRAGMA foreign_keys = OFF;

BEGIN;

ALTER TABLE ryczalt_przychod ADD COLUMN najem_prywatny INTEGER
    CHECK (najem_prywatny IN (0, 1));

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'skladka_zdrowotna', 'zaliczka_pit', 'vat', 'zaliczka_cit',
        'skladki_zus_platnika', 'zaliczka_pit4', 'doplata_z_zeznania',
        'skladki_spoleczne_wlasciciela', 'zaliczka_ryczaltu'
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
    CHECK (dekret_id IS NULL OR kpir_wpis_id IS NULL)
);

INSERT INTO wplata_nowa (
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id,
    dekret_id, kpir_wpis_id
)
SELECT
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id,
    dekret_id, kpir_wpis_id
FROM wplata;

DROP TABLE wplata;
ALTER TABLE wplata_nowa RENAME TO wplata;

CREATE INDEX idx_wplata_rodzaj_data ON wplata (rodzaj, data_wplaty);
CREATE INDEX idx_wplata_rodzaj_okres ON wplata (rodzaj, okres);

CREATE UNIQUE INDEX uq_wplata_wyciag_pozycja
    ON wplata (wyciag_pozycja_id)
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
