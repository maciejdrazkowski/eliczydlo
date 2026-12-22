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

-- Zaliczka od dostawcy (ZAL zakupu). Dekret zaliczki idzie na konto zaliczek podane przez właściciela
-- (plan wzorcowy go nie ma), a VAT naliczony od faktury zaliczkowej na 222. Wiersz wiąże zaliczkę z jej
-- rozrachunkiem i z zasadami odliczenia, z którymi została zadekretowana, bo faktura końcowa musi je
-- powtórzyć. Rozliczenie zdejmuje zaliczkę dekretem pomocniczym (`rozliczenie_zaliczki_zakupu`) i wiąże ją
-- z fakturą końcową. Rozliczona zaliczka ma wszystkie trzy kolumny rozliczenia, nierozliczona żadnej.
CREATE TABLE IF NOT EXISTS zaliczka_zakupu (
    faktura_zakupu_id INTEGER PRIMARY KEY REFERENCES faktura_zakupu (id),
    dekret_id INTEGER NOT NULL REFERENCES dekret (id),
    rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
    konto_zaliczek TEXT NOT NULL,
    prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    proporcja TEXT,
    srodek_trwaly INTEGER NOT NULL CHECK (srodek_trwaly IN (0, 1)),
    rozliczona_przez_faktura_id INTEGER REFERENCES faktura_zakupu (id),
    dekret_faktury_koncowej_id INTEGER REFERENCES dekret (id),
    dekret_rozliczenia_id INTEGER REFERENCES dekret (id),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (
        (rozliczona_przez_faktura_id IS NULL) = (dekret_faktury_koncowej_id IS NULL)
        AND (rozliczona_przez_faktura_id IS NULL) = (dekret_rozliczenia_id IS NULL)
    )
);

CREATE TRIGGER IF NOT EXISTS trg_zaliczka_zakupu_entity_id
AFTER INSERT ON zaliczka_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zaliczka_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
