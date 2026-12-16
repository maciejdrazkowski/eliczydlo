-- Migracja 0135: `wplata.rodzaj` dopuszcza `skladki_spoleczne_wlasciciela`.
--
-- Składki społeczne właściciela JDG (emerytalne, rentowe, chorobowe, wypadkowe)
-- wpłacone na rachunek składkowy ZUS. Odlicza się je od dochodu w zeznaniu
-- rocznym (art. 26 ust. 1 pkt 2 lit. a ustawy o PIT), kasowo: według dnia
-- wpłaty, nie okresu, za który się należą. Okres to miesiąc RRRR-MM.
--
-- CHECK zawiera też `doplata_z_zeznania` z migracji 0112. Tabela jest
-- przebudowywana od zera (ta sama procedura co 0084 i 0112), więc wartość
-- dopisana wcześniej musi zostać w definicji, inaczej przebudowa by ją
-- odrzuciła.
--
-- Tabela `wplata` jest przebudowywana, bo CHECK na `rodzaj` jest zaszyty w
-- definicji. Odtwarzane są wszystkie indeksy i wyzwalacze, bo `DROP TABLE`
-- zabiera je razem z tabelą.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'skladka_zdrowotna', 'zaliczka_pit', 'vat', 'zaliczka_cit',
        'skladki_zus_platnika', 'zaliczka_pit4', 'doplata_z_zeznania',
        'skladki_spoleczne_wlasciciela'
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
