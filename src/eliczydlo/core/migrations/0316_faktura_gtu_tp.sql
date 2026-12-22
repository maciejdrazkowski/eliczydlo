-- GTU i TP wybrane przy wystawieniu faktury sprzedaży. Dokończenie dekretacji dotąd zasilało rejestr
-- VAT wartościami domyślnymi, bo wybór z wystawienia nie był nigdzie zapisany.
--
-- NULL znaczy: nie zapisano, czyli faktura wystawiona przed tą migracją. Dokończenie takiej faktury
-- odmawia, zamiast zgadywać oznaczenia. Wystawienie zapisuje obie kolumny zawsze ('' i 0 znaczą: nie dotyczy).
ALTER TABLE faktura_sprzedazy ADD COLUMN gtu TEXT;

ALTER TABLE faktura_sprzedazy ADD COLUMN tp INTEGER CHECK (tp IN (0, 1));

-- Zwrot nadpłaty zaliczki i dopłata do zaliczki z wyciągu (`ksiegi rozrachunki zaliczka-z-wyciagu`).
-- Konto 201 to zobowiązanie wobec odbiorcy bez rozrachunku, więc pozycja wyciągu nie ma wiersza
-- `rozliczenie_rozrachunku`, którym bank łączy się z księgą. Ta tabela wiąże pozycję z dekretem zwrotu
-- albo dopłaty i zdejmuje ją z listy „bez rozliczenia”. Pozycja wiąże się tylko raz.
CREATE TABLE IF NOT EXISTS zaliczka_ruch_wyciagu (
    pozycja_id INTEGER PRIMARY KEY REFERENCES wyciag_pozycja (id),
    dekret_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id),
    faktura_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('zwrot', 'doplata')),
    kwota_grosze INTEGER NOT NULL CHECK (kwota_grosze > 0),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_zaliczka_ruch_wyciagu_entity_id
AFTER INSERT ON zaliczka_ruch_wyciagu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zaliczka_ruch_wyciagu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
