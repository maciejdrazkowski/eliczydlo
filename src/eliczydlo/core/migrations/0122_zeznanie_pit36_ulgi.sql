-- Migracja 0122: ulgi i odliczenia zeznania PIT-36(32) za rok, których program nie zna
-- z księgi: dzieci do ulgi na dzieci (art. 27f ustawy o PIT), wpłaty na IKZE (art. 26 ust. 1
-- pkt 2b), darowizny (art. 26 ust. 1 pkt 9) i wydatki na internet (art. 26 ust. 1 pkt 6a).
-- Człowiek wpisuje je poleceniem `podatki pit36-ulgi`. Kwoty w groszach, daty RRRR-MM-DD.
-- Brak wiersza nie oznacza zera w każdej tabeli: program nie liczy ulgi, której nie ma
-- w bazie, a przy odliczeniach z limitem wpisane kwoty są sprawdzane przed zapisem.

CREATE TABLE IF NOT EXISTS zeznanie_pit36_dziecko (
    id INTEGER PRIMARY KEY,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    imie TEXT NOT NULL CHECK (length(trim(imie)) > 0),
    nazwisko TEXT NOT NULL CHECK (length(trim(nazwisko)) > 0),
    data_urodzenia TEXT NOT NULL CHECK (data_urodzenia GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    pesel TEXT CHECK (pesel IS NULL OR pesel GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'),
    miesiace INTEGER NOT NULL CHECK (miesiace BETWEEN 0 AND 12),
    odlicza TEXT NOT NULL CHECK (odlicza IN ('podatnik', 'malzonek')),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_zeznanie_pit36_dziecko_rok ON zeznanie_pit36_dziecko (rok);

CREATE TABLE IF NOT EXISTS zeznanie_pit36_ikze_wplata (
    id INTEGER PRIMARY KEY,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    data_wplaty TEXT NOT NULL CHECK (data_wplaty GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_zeznanie_pit36_ikze_wplata_rok ON zeznanie_pit36_ikze_wplata (rok);

CREATE TABLE IF NOT EXISTS zeznanie_pit36_darowizna (
    id INTEGER PRIMARY KEY,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN (
        'pozytku', 'kultu', 'krwiodawstwa', 'ksztalcenia', 'odbudowy', 'odrebna')),
    nazwa_obdarowanego TEXT NOT NULL CHECK (length(trim(nazwa_obdarowanego)) > 0),
    identyfikator TEXT NOT NULL CHECK (length(trim(identyfikator)) > 0),
    kraj TEXT NOT NULL CHECK (kraj GLOB '[A-Z][A-Z]'),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_zeznanie_pit36_darowizna_rok ON zeznanie_pit36_darowizna (rok);

CREATE TABLE IF NOT EXISTS zeznanie_pit36_internet (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 2000 AND 2100),
    rok_pierwszego_odliczenia INTEGER NOT NULL CHECK (rok_pierwszego_odliczenia BETWEEN 2000 AND 2100),
    wydatki_grosze INTEGER NOT NULL CHECK (wydatki_grosze >= 0),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (rok_pierwszego_odliczenia <= rok)
);
