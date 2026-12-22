-- Migracja 0344: źródło `dzialalnosc_osobista` w informacjach PIT-11 (PIT-37). Kolumny stanu cywilnego
-- i małżonka rozliczającego się osobno w PIT-36 dodaje migracja 0374.
--
-- Nowe źródło PIT-37 `dzialalnosc_osobista` (umowa zlecenia, dzieło). CHECK na `zrodlo` w tabeli
-- `informacja_pit` (migracja 0046) nie da się rozszerzyć przez ALTER, więc tabela jest przebudowywana.
-- Przepisanie zachowuje id, kwoty i znaczniki czasu wszystkich wierszy. Indeksy i wyzwalacz `entity_id`
-- tworzone są od nowa po zmianie nazwy.

CREATE TABLE informacja_pit_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL CHECK (rok >= 2000),
    rodzaj_informacji TEXT NOT NULL
        CHECK (rodzaj_informacji IN ('PIT-11', 'PIT-11A', 'PIT-40A')),
    platnik_nazwa TEXT NOT NULL CHECK (length(platnik_nazwa) > 0),
    platnik_nip TEXT NOT NULL CHECK (length(platnik_nip) = 10),
    zrodlo TEXT NOT NULL
        CHECK (zrodlo IN ('stosunek_pracy', 'dzialalnosc_osobista', 'emerytura_renta', 'inne_zrodla')),
    przychod TEXT NOT NULL
        CHECK (przychod GLOB '[0-9]*.[0-9][0-9]' AND przychod NOT GLOB '*[^0-9.]*' AND przychod NOT GLOB '*.*.*'),
    koszty_uzyskania TEXT NOT NULL
        CHECK (koszty_uzyskania GLOB '[0-9]*.[0-9][0-9]' AND koszty_uzyskania NOT GLOB '*[^0-9.]*' AND koszty_uzyskania NOT GLOB '*.*.*'),
    dochod TEXT NOT NULL
        CHECK (dochod GLOB '*[0-9].[0-9][0-9]' AND dochod NOT GLOB '*[^0-9.-]*'
               AND dochod NOT GLOB '*.*.*' AND dochod NOT GLOB '*?-*'),
    zaliczka TEXT NOT NULL
        CHECK (zaliczka GLOB '[0-9]*.[0-9][0-9]' AND zaliczka NOT GLOB '*[^0-9.]*' AND zaliczka NOT GLOB '*.*.*'),
    skladki_spoleczne TEXT NOT NULL
        CHECK (skladki_spoleczne GLOB '[0-9]*.[0-9][0-9]' AND skladki_spoleczne NOT GLOB '*[^0-9.]*' AND skladki_spoleczne NOT GLOB '*.*.*'),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

INSERT INTO informacja_pit_nowa (
    id, rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, przychod, koszty_uzyskania,
    dochod, zaliczka, skladki_spoleczne, uwagi, utworzono, entity_id
)
SELECT
    id, rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, przychod, koszty_uzyskania,
    dochod, zaliczka, skladki_spoleczne, uwagi, utworzono, entity_id
  FROM informacja_pit;

-- Licznik AUTOINCREMENT starej tabeli przechodzi na nową przed `DROP` (jak w 0047): `DROP TABLE` kasuje
-- jej wiersz w `sqlite_sequence`, a bez tego id usuniętej informacji PIT wróciłoby do obiegu. Nowa tabela
-- dostaje licznik równy najwyższemu z obu: UPDATE, gdy INSERT założył już wiersz, INSERT, gdy go nie ma.
UPDATE sqlite_sequence
   SET seq = max(seq, coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'informacja_pit'), 0))
 WHERE name = 'informacja_pit_nowa';

INSERT INTO sqlite_sequence (name, seq)
SELECT 'informacja_pit_nowa', seq
  FROM sqlite_sequence
 WHERE name = 'informacja_pit'
   AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'informacja_pit_nowa');

DROP TABLE informacja_pit;

ALTER TABLE informacja_pit_nowa RENAME TO informacja_pit;

CREATE INDEX IF NOT EXISTS idx_informacja_pit_rok
    ON informacja_pit (rok, zrodlo);

CREATE INDEX IF NOT EXISTS idx_informacja_pit_entity
    ON informacja_pit (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_informacja_pit_entity_id
AFTER INSERT ON informacja_pit
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE informacja_pit
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
