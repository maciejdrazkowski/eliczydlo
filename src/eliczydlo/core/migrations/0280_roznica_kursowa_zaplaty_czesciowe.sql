-- Migracja 0280: różnica kursowa z art. 24c ustawy o PIT przy kilku zapłatach tej samej
-- faktury w walucie obcej, każdej z rachunku w złotych.
--
-- POWÓD. Migracja 0133 dała UNIQUE na `faktura_zakupu_id` i `faktura_sprzedazy_id`, więc
-- faktura miała jeden wiersz różnicy, a druga część zapłaty była odmawiana. Każda część
-- zapłaty ma jednak własną różnicę (art. 24c ust. 3: „w dniu zapłaty”), więc wierszy na
-- fakturę ma być tyle, ile zapłat. Potrzebna jest też kwota w walucie faktury, którą
-- pokrywa każda zapłata: bez niej nie da się sprawdzić, że części nie przekraczają brutto,
-- ani policzyć części netto następnej zapłaty.
--
-- Nowa kolumna `kwota_waluty` to część brutto faktury w jej walucie, pokryta tą pozycją.
-- Wiersze sprzed tej migracji dostają brutto faktury jako kwotę w walucie. To zakłada zapłatę
-- całej faktury, a nie zawsze jest prawdą: rachunek w walucie faktury wymagał całej faktury,
-- ale rachunek w złotych przed tą zmianą nie sprawdzał kwoty w walucie i liczył różnicę z całej
-- faktury, więc częściowy przelew z tamtego czasu mógł zostać zapisany jako pełna zapłata.
-- Migracja tego nie wykrywa i nie przelicza różnic. Takie wiersze trzeba sprawdzić ręcznie.
-- Zapłaty sprzed tej gałęzi z zerową różnicą nie mają wiersza (main wtedy go nie zapisywał),
-- a migracja ich nie uzupełnia. Przypisanie takiej pozycji odmawia kolejnych zapłat tej faktury
-- (`bank.roznica_inna_pozycja_bez_wiersza`), dopóki nikt nie ustali, ile pokryła.
--
-- `kpir_wpis_id` przestaje być wymagany: gdy zapłata wypadnie co do grosza po kursie NBP,
-- różnicy nie ma i wpisu KPiR nie ma, ale jej kwota w walucie nadal zajmuje część faktury,
-- więc wiersz zostaje. NULL w UNIQUE nie koliduje.
--
-- Przebudowa tabeli, bo SQLite nie zdejmuje UNIQUE przez ALTER. Nikt nie ma klucza obcego do
-- `roznica_kursowa`, więc przebudowa nie dotyka innych tabel. Licznik AUTOINCREMENT jest
-- przenoszony, żeby numer usuniętego wiersza nie wrócił do innej zapłaty. Sumy części na
-- fakturze pilnuje kod (`kpir/roznice_kursowe.py`), w jednej transakcji z przypisaniem.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE roznica_kursowa_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL UNIQUE REFERENCES wyciag_pozycja (id),
    faktura_zakupu_id INTEGER REFERENCES faktura_zakupu (id),
    faktura_sprzedazy_id INTEGER REFERENCES faktura_sprzedazy (id),
    data_platnosci TEXT NOT NULL,                 -- 'YYYY-MM-DD', dzień zapłaty albo wpływu
    -- Część brutto faktury w jej walucie, jaką pokrywa ta zapłata. Dziesiętny TEXT, jak kwoty.
    kwota_waluty TEXT NOT NULL CHECK (CAST(kwota_waluty AS REAL) > 0),
    wartosc_nbp_pln TEXT NOT NULL,
    wartosc_platnosci_pln TEXT NOT NULL,
    kurs_platnosci TEXT,
    -- NULL, gdy różnica tej zapłaty wyszła zero i wpis KPiR nie powstał.
    kpir_wpis_id INTEGER UNIQUE REFERENCES kpir_wpis (id),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((faktura_zakupu_id IS NULL) <> (faktura_sprzedazy_id IS NULL))
);

-- Licznik idzie przed danymi, jak w 0203: wiersze z jawnym `id` podnoszą go tylko do największego
-- numeru, a numery usuniętych ostatnich wierszy mają zostać zajęte.
INSERT INTO sqlite_sequence (name, seq)
SELECT 'roznica_kursowa_nowa', seq FROM sqlite_sequence WHERE name = 'roznica_kursowa';

INSERT INTO roznica_kursowa_nowa (
    id, pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, kwota_waluty,
    wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id, utworzono_ts, entity_id
)
SELECT
    r.id, r.pozycja_id, r.faktura_zakupu_id, r.faktura_sprzedazy_id, r.data_platnosci,
    COALESCE(
        (SELECT f.brutto FROM faktura_zakupu f WHERE f.id = r.faktura_zakupu_id),
        (SELECT f.brutto FROM faktura_sprzedazy f WHERE f.id = r.faktura_sprzedazy_id)
    ),
    r.wartosc_nbp_pln, r.wartosc_platnosci_pln, r.kurs_platnosci, r.kpir_wpis_id,
    r.utworzono_ts, r.entity_id
FROM roznica_kursowa r;

DROP TABLE roznica_kursowa;
ALTER TABLE roznica_kursowa_nowa RENAME TO roznica_kursowa;

-- Zapytania o części jednej faktury (suma pokrytej kwoty przy nowej zapłacie).
CREATE INDEX idx_roznica_kursowa_zakup ON roznica_kursowa (faktura_zakupu_id)
    WHERE faktura_zakupu_id IS NOT NULL;
CREATE INDEX idx_roznica_kursowa_sprzedaz ON roznica_kursowa (faktura_sprzedazy_id)
    WHERE faktura_sprzedazy_id IS NOT NULL;

CREATE TRIGGER trg_roznica_kursowa_entity_id
AFTER INSERT ON roznica_kursowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE roznica_kursowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
