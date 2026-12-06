-- Migracja 0029: `wplata.rodzaj` dopuszcza 'vat'.
--
-- Do tej migracji CHECK dopuszczał wyłącznie 'skladka_zdrowotna' i
-- 'zaliczka_pit' (migracja 0013) — VAT nie miał gdzie się zarejestrować
-- jako wpłata. Skutek widać było na ekranach „Podatki > Płatności"
-- i „Rozliczenie miesiąca >
-- Płatności" (sekcja 31): oba pokazują wiersz `VAT`, ale przycisk
-- „Zarejestruj wpłatę"/„Zarejestruj płatność" dla niego odmawiałby
-- `IntegrityError` z bazy zamiast czytelnej odmowy domenowej — surowy
-- błąd silnika bazy zamiast komunikatu pod odbiorcę, dokładnie ten
-- rodzaj luki, przed którym broni odmowa `podatki.wplata` z `podatki/wplaty.py`
-- dla pozostałych dwóch rodzajów.
--
-- SQLite nie umie zmienić CHECK istniejącej kolumny bez przebudowy
-- całej tabeli (ten sam powód, dla którego migracja 0014 ominęła zmianę
-- CHECK-u `faktura_sprzedazy.status`, budując zamiast tego osobną
-- tabelę `proba_wysylki_ksef`).
--
-- **Uwaga: pierwsza wersja tej migracji
-- gubiła `entity_id`, `wyciag_pozycja_id`, `pewnosc_uzgodnienia`, ich
-- CHECK, indeks `uq_wplata_wyciag_pozycja` i wyzwalacz `trg_wplata_
-- entity_id` — wszystko dopisane do `wplata` migracjami 0016 i 0026 PO
-- migracji 0013, na której pierwsza wersja się wzorowała. Przebudowa
-- tabeli w SQLite nie kopiuje niczego, czego się jawnie nie wypisze —
-- ani kolumn, ani wyzwalaczy, ani indeksów. Definicja niżej pochodzi z
-- `PRAGMA table_info(wplata)`/`sqlite_master` odczytanych NA ŻYWO na
-- bazie zmigrowanej do 0028 (włącznie), nie z pamięci ani z samej
-- migracji 0013.

PRAGMA foreign_keys = OFF;

CREATE TABLE wplata_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('skladka_zdrowotna', 'zaliczka_pit', 'vat')),
    data_wplaty TEXT NOT NULL CHECK (length(data_wplaty) = 10),
    okres TEXT NOT NULL CHECK (length(okres) = 7),
    kwota TEXT NOT NULL CHECK (length(kwota) > 0),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    -- migracja 0016 — znacznik podmiotu.
    entity_id TEXT NOT NULL DEFAULT '',
    -- migracja 0026 — opcjonalne wiązanie z pozycją wyciągu bankowego
    -- (uzgodnienie wpłaty z bankiem) i pewność tego wiązania; CHECK
    -- pilnuje, że oba pola są albo razem puste, albo razem wypełnione.
    wyciag_pozycja_id INTEGER REFERENCES wyciag_pozycja (id),
    pewnosc_uzgodnienia TEXT
        CHECK (
            (wyciag_pozycja_id IS NULL AND pewnosc_uzgodnienia IS NULL)
            OR (wyciag_pozycja_id IS NOT NULL
                AND pewnosc_uzgodnienia IS NOT NULL
                AND pewnosc_uzgodnienia IN ('pewne', 'niepewne'))
        )
);

INSERT INTO wplata_nowa (
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia
)
SELECT
    id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono,
    entity_id, wyciag_pozycja_id, pewnosc_uzgodnienia
FROM wplata;

DROP TABLE wplata;
ALTER TABLE wplata_nowa RENAME TO wplata;

CREATE INDEX idx_wplata_rodzaj_data ON wplata (rodzaj, data_wplaty);
CREATE INDEX idx_wplata_rodzaj_okres ON wplata (rodzaj, okres);

-- `DROP TABLE` zabiera indeksy i wyzwalacze razem z tabelą — oba trzeba
-- odtworzyć jawnie, tekst dosłownie ze `sqlite_master` sprzed przebudowy.
CREATE UNIQUE INDEX uq_wplata_wyciag_pozycja
    ON wplata (wyciag_pozycja_id)
    WHERE wyciag_pozycja_id IS NOT NULL;

CREATE TRIGGER trg_wplata_entity_id
AFTER INSERT ON wplata
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wplata
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

PRAGMA foreign_keys = ON;
