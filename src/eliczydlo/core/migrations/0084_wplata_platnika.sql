-- Migracja 0084: wpłaty płatnika składek i zaliczki PIT-4 w rejestrze wpłat.
--
-- `skladki_zus_platnika` to wpłata należności z deklaracji ZUS DRA płatnika
-- (IX.02: składki ubezpieczonych i płatnika, zdrowotna, FP, FS i FGŚP) na
-- rachunek składkowy; `okres` to miesiąc DRA (miesiąc wypłaty listy).
-- `zaliczka_pit4` to zaliczka na PIT-4 płatnika (mikrorachunek podatkowy).
--
-- Tabela `wplata` jest przebudowywana, bo CHECK na `rodzaj` jest zaszyty w
-- definicji (ta sama procedura co 0037 i 0029). Odtwarzane są wszystkie
-- indeksy i wyzwalacze, bo `DROP TABLE` zabiera je razem z tabelą: z 0016,
-- 0026, 0029, 0037 i 0045. Dochodzą dwie kolumny wiązania:
--   * `dekret_id` — dekret zapłaty składek spółki (Wn 225 / Ma 130),
--   * `kpir_wpis_id` — wpis KPiR kol. 15 ze składkami płatnika (JDG).
-- Każda wpłata wiąże co najwyżej jeden z nich (CHECK).

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'skladka_zdrowotna', 'zaliczka_pit', 'vat', 'zaliczka_cit',
        'skladki_zus_platnika', 'zaliczka_pit4'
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
    -- ta migracja — wiązanie z księgą: dekret zapłaty (spółka) albo wpis KPiR
    -- kol. 15 (JDG). Najwyżej jedno z dwóch.
    dekret_id INTEGER REFERENCES dekret (id),
    kpir_wpis_id INTEGER REFERENCES kpir_wpis (id),
    CHECK (dekret_id IS NULL OR kpir_wpis_id IS NULL)
);

INSERT INTO wplata_nowa (
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id
)
SELECT
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id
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
