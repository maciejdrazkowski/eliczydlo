-- Migracja 0120: dane zeznania PIT-36(32) za rok, których program nie zna z księgi:
-- adres zamieszkania podatnika (wzór wymaga go w rozbiciu na pola) i małżonek we
-- wspólnym rozliczeniu (art. 6 ust. 2 ustawy o PIT) z jego dochodem ze stosunku pracy.
-- Program nie zgaduje adresu ani dochodu małżonka: wpisuje je człowiek przez
-- `podatki pit36-dane ustaw`. Jeden wiersz na rok, korekta zastępuje wiersz.
-- Kwoty w groszach (przychód, koszty) i w pełnych złotych (zaliczka pobrana przez
-- płatnika, jak w PIT-11), zgodnie z pozycjami wzoru.
-- Brak wiersza za rok: zeznanie odmawia z komunikatem, nie wypełnia wartości domyślnej.

CREATE TABLE IF NOT EXISTS zeznanie_pit36_dane (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 2000 AND 2100),
    wojewodztwo TEXT NOT NULL CHECK (length(trim(wojewodztwo)) > 0),
    powiat TEXT NOT NULL CHECK (length(trim(powiat)) > 0),
    gmina TEXT NOT NULL CHECK (length(trim(gmina)) > 0),
    miejscowosc TEXT NOT NULL CHECK (length(trim(miejscowosc)) > 0),
    kod_pocztowy TEXT NOT NULL CHECK (kod_pocztowy GLOB '[0-9][0-9]-[0-9][0-9][0-9]'),
    ulica TEXT,
    nr_domu TEXT NOT NULL CHECK (length(trim(nr_domu)) > 0),
    nr_lokalu TEXT,
    malzonek_nip TEXT,
    malzonek_imie TEXT,
    malzonek_nazwisko TEXT,
    malzonek_data_urodzenia TEXT CHECK (malzonek_data_urodzenia IS NULL OR malzonek_data_urodzenia GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    malzonek_przychod_grosze INTEGER CHECK (malzonek_przychod_grosze IS NULL OR malzonek_przychod_grosze >= 0),
    malzonek_koszty_grosze INTEGER CHECK (malzonek_koszty_grosze IS NULL OR malzonek_koszty_grosze >= 0),
    malzonek_zaliczka_zl INTEGER CHECK (malzonek_zaliczka_zl IS NULL OR malzonek_zaliczka_zl >= 0),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (malzonek_nip IS NULL AND malzonek_imie IS NULL AND malzonek_nazwisko IS NULL
            AND malzonek_data_urodzenia IS NULL AND malzonek_przychod_grosze IS NULL
            AND malzonek_koszty_grosze IS NULL AND malzonek_zaliczka_zl IS NULL)
        OR
        (malzonek_nip IS NOT NULL AND malzonek_imie IS NOT NULL AND malzonek_nazwisko IS NOT NULL
            AND malzonek_data_urodzenia IS NOT NULL AND malzonek_przychod_grosze IS NOT NULL
            AND malzonek_koszty_grosze IS NOT NULL AND malzonek_zaliczka_zl IS NOT NULL)
    ),
    CHECK (malzonek_koszty_grosze IS NULL OR malzonek_koszty_grosze <= malzonek_przychod_grosze)
);
