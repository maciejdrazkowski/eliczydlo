-- Migracja 0344: stan cywilny podatnika, sposób zaliczek małżonka i dochód małżonka rozliczającego się
-- osobno w zeznaniu PIT-36 (tabela `zeznanie_pit36_dane`, migracja 0120).
--
-- Próg ulgi na dzieci (art. 27f ust. 2 pkt 1 lit. a) to 112 000 zł łącznie dla podatnika i małżonka
-- pozostających w związku małżeńskim przez cały rok, także wtedy, gdy rozliczają się osobno. Program musi
-- więc znać stan cywilny oraz dochód i składki małżonka przy każdym rozliczeniu. Sposób zaliczek małżonka
-- idzie do pozycji P_53 albo P_55 przy wspólnym rozliczeniu (art. 44 ust. 3g i 6b).
--
-- Nowe kolumny są NULL dla istniejących wierszy. Program nie zgaduje: zeznanie z ulgą na dzieci odmawia,
-- dopóki stan cywilny nie zostanie wpisany, a wspólne rozliczenie odmawia bez sposobu zaliczek małżonka.

ALTER TABLE zeznanie_pit36_dane ADD COLUMN stan_cywilny TEXT
    CHECK (stan_cywilny IS NULL OR stan_cywilny IN ('malzenstwo_caly_rok', 'inny'));

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_sposob_zaliczek TEXT
    CHECK (malzonek_sposob_zaliczek IS NULL OR malzonek_sposob_zaliczek IN ('miesieczne', 'kwartalne', 'uproszczone'));

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_osobno_dochod_grosze INTEGER
    CHECK (malzonek_osobno_dochod_grosze IS NULL OR malzonek_osobno_dochod_grosze >= 0);

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_osobno_skladki_grosze INTEGER
    CHECK (malzonek_osobno_skladki_grosze IS NULL OR malzonek_osobno_skladki_grosze >= 0);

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
