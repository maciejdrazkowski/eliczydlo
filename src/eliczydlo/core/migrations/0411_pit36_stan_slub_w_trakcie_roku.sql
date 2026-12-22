-- Migracja 0411: stan cywilny „ślub w trakcie roku" w zeznaniu PIT-36.
--
-- POWÓD. Małżeństwo zawarte w trakcie roku nie spełnia lit. a art. 27f ust. 2 pkt 1 ustawy o PIT
-- (małżeństwo przez cały rok, próg 112 000 zł łącznie), a lit. b („w tym również przez część roku
-- podatkowego”) daje próg 56 000 zł liczony od dochodu podatnika. Wspólne rozliczenie tego roku dalej
-- wymaga małżonka (art. 6 ust. 2 pkt 2), więc stan `malzenstwo_caly_rok` nie opisuje tej sytuacji.
--
-- PRZEBUDOWA, BO ZMIENIA SIĘ CHECK KOLUMNY `stan_cywilny`. SQLite nie zmienia CHECK przez ALTER (patrz
-- 0041 i 0067), więc tabela idzie procedurą z tych migracji: nowa tabela, `INSERT … SELECT`, straż liczby
-- wierszy, `DROP`, `RENAME`, odtworzony wyzwalacz.
-- Na `zeznanie_pit36_dane` nie wskazuje żadna tabela (kluczem jest `rok`), więc `PRAGMA foreign_keys`
-- nie jest potrzebne i migracja nie dotyka tego ustawienia.
--
-- Definicja niżej składa się z migracji 0120, 0253, 0275, 0373 i 0374 w kolejności, w jakiej dodawały kolumny
-- (kolejność kolumn zostaje, bo czyta ją kod po nazwach, a test migracji porównuje `PRAGMA table_info`
-- przed i po). Jedyna zmiana to lista wartości `stan_cywilny`. Jedyny wyzwalacz tej tabeli to
-- `trg_zeznanie_pit36_dane_entity_id` z migracji 0372; odtworzono go tu dosłownie.

CREATE TABLE zeznanie_pit36_dane_nowa (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 2000 AND 2100),
    wojewodztwo TEXT NOT NULL CHECK (length(trim(wojewodztwo)) > 0),
    powiat TEXT NOT NULL CHECK (length(trim(powiat)) > 0),
    gmina TEXT NOT NULL CHECK (length(trim(gmina)) > 0),
    miejscowosc TEXT NOT NULL CHECK (length(trim(miejscowosc)) > 0),
    kod_pocztowy TEXT NOT NULL CHECK (kod_pocztowy GLOB '[0-9][0-9]-[0-9][0-9][0-9]'),
    ulica TEXT,
    nr_domu TEXT NOT NULL CHECK (length(trim(nr_domu)) > 0),
    nr_lokalu TEXT,
    malzonek_identyfikator TEXT,
    malzonek_imie TEXT,
    malzonek_nazwisko TEXT,
    malzonek_data_urodzenia TEXT CHECK (malzonek_data_urodzenia IS NULL OR malzonek_data_urodzenia GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    malzonek_przychod_grosze INTEGER CHECK (malzonek_przychod_grosze IS NULL OR malzonek_przychod_grosze >= 0),
    malzonek_koszty_grosze INTEGER CHECK (malzonek_koszty_grosze IS NULL OR malzonek_koszty_grosze >= 0),
    malzonek_zaliczka_zl INTEGER CHECK (malzonek_zaliczka_zl IS NULL OR malzonek_zaliczka_zl >= 0),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    -- migracja 0253.
    malzonek_skladki_spoleczne_grosze INTEGER
        CHECK (malzonek_skladki_spoleczne_grosze IS NULL OR malzonek_skladki_spoleczne_grosze >= 0),
    -- migracja 0275.
    malzonek_rodzaj_identyfikatora TEXT
        CHECK (malzonek_rodzaj_identyfikatora IS NULL OR malzonek_rodzaj_identyfikatora IN ('nip', 'pesel')),
    -- migracja 0373.
    malzonek_sposob_zaliczek TEXT
        CHECK (malzonek_sposob_zaliczek IS NULL OR malzonek_sposob_zaliczek IN ('miesieczne', 'kwartalne', 'uproszczone')),
    -- migracja 0374, z nowym stanem z tej migracji.
    stan_cywilny TEXT
        CHECK (stan_cywilny IS NULL OR stan_cywilny IN ('malzenstwo_caly_rok', 'slub_w_trakcie_roku', 'inny')),
    malzonek_osobno_dochod_grosze INTEGER
        CHECK (malzonek_osobno_dochod_grosze IS NULL OR malzonek_osobno_dochod_grosze >= 0),
    malzonek_osobno_skladki_grosze INTEGER
        CHECK (malzonek_osobno_skladki_grosze IS NULL OR malzonek_osobno_skladki_grosze >= 0),
    CHECK (
        (malzonek_identyfikator IS NULL AND malzonek_imie IS NULL AND malzonek_nazwisko IS NULL
            AND malzonek_data_urodzenia IS NULL AND malzonek_przychod_grosze IS NULL
            AND malzonek_koszty_grosze IS NULL AND malzonek_zaliczka_zl IS NULL)
        OR
        (malzonek_identyfikator IS NOT NULL AND malzonek_imie IS NOT NULL AND malzonek_nazwisko IS NOT NULL
            AND malzonek_data_urodzenia IS NOT NULL AND malzonek_przychod_grosze IS NOT NULL
            AND malzonek_koszty_grosze IS NOT NULL AND malzonek_zaliczka_zl IS NOT NULL)
    ),
    CHECK (malzonek_koszty_grosze IS NULL OR malzonek_koszty_grosze <= malzonek_przychod_grosze)
);

INSERT INTO zeznanie_pit36_dane_nowa (
    rok, wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, ulica, nr_domu, nr_lokalu,
    malzonek_identyfikator, malzonek_imie, malzonek_nazwisko, malzonek_data_urodzenia,
    malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl, wpisano_ts, entity_id,
    malzonek_skladki_spoleczne_grosze, malzonek_rodzaj_identyfikatora, malzonek_sposob_zaliczek,
    stan_cywilny, malzonek_osobno_dochod_grosze, malzonek_osobno_skladki_grosze
)
SELECT
    rok, wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, ulica, nr_domu, nr_lokalu,
    malzonek_identyfikator, malzonek_imie, malzonek_nazwisko, malzonek_data_urodzenia,
    malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl, wpisano_ts, entity_id,
    malzonek_skladki_spoleczne_grosze, malzonek_rodzaj_identyfikatora, malzonek_sposob_zaliczek,
    stan_cywilny, malzonek_osobno_dochod_grosze, malzonek_osobno_skladki_grosze
FROM zeznanie_pit36_dane;

-- Straż: przed `DROP` liczba wierszy obu tabel musi być równa. Różnica odmawia i transakcja się wycofuje.
CREATE TABLE _migracja_0411_straz (
    roznica INTEGER NOT NULL CHECK (roznica = 0)
);
INSERT INTO _migracja_0411_straz (roznica)
    SELECT (SELECT count(*) FROM zeznanie_pit36_dane) - (SELECT count(*) FROM zeznanie_pit36_dane_nowa);
DROP TABLE _migracja_0411_straz;

-- `DROP TABLE` zabiera wyzwalacz razem z tabelą, więc odtwarzany jest tu po `RENAME`.
DROP TABLE zeznanie_pit36_dane;
ALTER TABLE zeznanie_pit36_dane_nowa RENAME TO zeznanie_pit36_dane;

CREATE TRIGGER trg_zeznanie_pit36_dane_entity_id
AFTER INSERT ON zeznanie_pit36_dane
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zeznanie_pit36_dane
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
