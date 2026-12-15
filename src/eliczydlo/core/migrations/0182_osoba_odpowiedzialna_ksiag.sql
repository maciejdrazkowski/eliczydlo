-- Osoba odpowiedzialna za treść zapisu (UoR art. 14 ust. 4): przy prowadzeniu
-- ksiąg komputerowo zapis ma nieść dane pozwalające ustalić tę osobę. Program
-- zapisuje ją na każdym nowym dekrecie z ustalonej wcześniej tabeli, a nie
-- z parametru polecenia, bo osoba prowadząca księgi jest jedna dla całego
-- okresu, a parametr w każdym poleceniu zmieniałby każdego klienta naraz.
--
-- Zmiana osoby to nowy wiersz z późniejszą datą `od`, nie UPDATE: dekret ma
-- wskazywać osobę obowiązującą w dniu zaksięgowania, a nie tę wpisaną dziś.
--
-- Istniejące dekrety zostają z NULL i nie są uzupełniane. Program nie zgaduje,
-- kto je zaksięgował. Odmowa z wyzwalacza dotyczy wyłącznie dekretów
-- wstawianych po tej migracji.

BEGIN;

CREATE TABLE IF NOT EXISTS osoba_odpowiedzialna_ksiag (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    nazwa TEXT NOT NULL CHECK (TRIM(nazwa) <> ''),
    od TEXT NOT NULL,                       -- 'YYYY-MM-DD', pierwszy dzień obowiązywania
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    UNIQUE (od)
);

ALTER TABLE dekret ADD COLUMN osoba_odpowiedzialna TEXT;

CREATE TRIGGER IF NOT EXISTS trg_dekret_osoba_przy_wstawieniu
BEFORE INSERT ON dekret
WHEN NEW.osoba_odpowiedzialna IS NULL OR TRIM(NEW.osoba_odpowiedzialna) = ''
BEGIN
    SELECT RAISE(ABORT, 'Dekret bez osoby odpowiedzialnej za treść zapisu (UoR art. 14 ust. 4). Ustal osobę odpowiedzialną za księgi przed księgowaniem.');
END;

COMMIT;
