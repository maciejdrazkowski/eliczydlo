-- Migracja 0284: `wplata.rodzaj` dopuszcza `zaliczka_pit8ar`.
--
-- Zryczałtowany podatek od zleceń i dzieł do progu 200 zł (art. 30 ust. 1 pkt 5a ustawy o PIT),
-- pobrany przez płatnika przy wypłacie, wpłaca się na mikrorachunek podatkowy pod symbolem PIT-8AR
-- (wykaz MF, część II, Lp. 4) do 20. dnia miesiąca następującego po wypłacie (art. 42 ust. 1).
-- Okres to miesiąc wypłaty RRRR-MM, jak przy `zaliczka_pit4`.
--
-- CHECK zawiera wszystkie rodzaje z migracji 0135 i z migracji 0252 (`zaliczka_ryczaltu`, zaliczka
-- na ryczałt art. 21 ust. 1 ustawy o zryczałtowanym podatku), plus `zaliczka_pit8ar`. Tabela jest
-- przebudowywana od zera (ta sama procedura co 0084, 0112, 0135 i 0252), więc wartość dopisana wcześniej
-- musi zostać w definicji, inaczej przebudowa by ją odrzuciła i zapis wpłaty ryczałtu padłby na CHECK.
-- Istniejące wpłaty przechodzą z tymi samymi `id` i kolumnami, także z powiązaniami z dekretem,
-- wpisem KPiR, dokumentem i pozycją wyciągu.
--
-- Kolejność: 0252 < 0284 < 0287. Migracja 0287 dodaje `okres_obrotowy_id` ALTER-em do tabeli, którą ta
-- przebudowa już zostawia, więc musi trafić po niej. Gdyby 0287 była zastosowana przed 0284, DROP TABLE
-- tej migracji zabrałby kolumnę razem z danymi; wydanie ma je więc zawsze w tej kolejności.
--
-- `DROP TABLE` zabiera indeksy i wyzwalacze razem z tabelą, więc wszystkie są odtwarzane.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'skladka_zdrowotna', 'zaliczka_pit', 'vat', 'zaliczka_cit',
        'skladki_zus_platnika', 'zaliczka_pit4', 'doplata_z_zeznania',
        'skladki_spoleczne_wlasciciela', 'zaliczka_ryczaltu', 'zaliczka_pit8ar'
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
