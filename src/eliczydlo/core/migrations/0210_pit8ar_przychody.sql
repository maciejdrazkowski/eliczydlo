-- Migracja 0210: przychody płatnika za wiersze PIT-8AR, po miesiącach wypłaty.
--
-- POWÓD. Zryczałtowany podatek od dywidend i odsetek (art. 30a ust. 1 ustawy o PIT) program
-- liczy z kwot, które płatnik wpisuje w wierszu formularza i miesiącu wypłaty; dotąd nie było
-- gdzie ich trzymać, więc PIT-8AR nie mógł powstać. Wiersz i miesiąc są kluczem: jedna kwota
-- na wiersz i miesiąc, poprawiana zapisem z tym samym kluczem. Kwota to tekst z dwoma
-- miejscami po przecinku (np. "126.32"), bez zaokrągleń w bazie; zaokrąglenie podatku robi
-- `podatki.pit8ar` (art. 63 § 1 Ordynacji podatkowej).

CREATE TABLE pit8ar_przychod (
    rok INTEGER NOT NULL CHECK (rok >= 2024),
    wiersz INTEGER NOT NULL CHECK (wiersz BETWEEN 1 AND 38),
    miesiac INTEGER NOT NULL CHECK (miesiac BETWEEN 1 AND 12),
    kwota TEXT NOT NULL CHECK (kwota GLOB '[0-9]*.[0-9][0-9]' AND kwota NOT GLOB '*[^0-9.]*'),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (rok, wiersz, miesiac)
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_pit8ar_przychod_entity_id
AFTER INSERT ON pit8ar_przychod
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pit8ar_przychod
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
