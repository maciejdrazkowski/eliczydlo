-- Wycena zobowiązań w walucie obcej na dzień bilansowy (UoR art. 30 ust. 1 i 4).
--
-- Jeden wiersz to jedna wycena jednej pozycji rozrachunkowej na jeden dzień bilansowy. Różnica
-- między wartością w walucie przeliczoną kursem NBP z tego dnia a wartością otwartą w księdze
-- idzie dwoma dekretami: pierwszym (na dzień bilansowy) i odwracającym (pierwszego dnia
-- następnego okresu, tą samą kwotą z zamienionymi stronami). Rozrachunek faktury zostaje jeden
-- i niezmieniony: zapłata rozlicza go po kursie z dnia faktury, a różnica zrealizowana liczy się
-- jak dotąd z jego kwoty w złotych.
--
-- Wiersz jest kasowany tylko przez storno wyceny (usługa `ksiegi wycena` cofnij), razem z jego
-- dekretami. Wtedy pozycja jest znów niewyceniona i można ją wycenić ponownie. Dlatego UNIQUE
-- na (rozrachunek, dzień) dotyczy wycen obowiązujących, a nie historii.
CREATE TABLE wycena_zobowiazania (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
    dzien TEXT NOT NULL CHECK (dzien GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    waluta TEXT NOT NULL CHECK (length(waluta) = 3 AND waluta = upper(waluta) AND waluta <> 'PLN'),
    -- Kwota otwarta w walucie obcej na dzień bilansowy, z dokładnością do grosza waluty.
    kwota_waluty TEXT NOT NULL,
    -- Średni kurs NBP z ostatniej tabeli ogłoszonej nie później niż dzień bilansowy, z numerem
    -- i datą tej tabeli: bez tego wyceny nie da się odtworzyć.
    kurs TEXT NOT NULL,
    tabela_nbp TEXT NOT NULL,
    data_kursu TEXT NOT NULL CHECK (data_kursu GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Wartość otwarta w księdze (pozostało z rozrachunku na dzień) i wartość po kursie bilansowym.
    wartosc_ksiegi_grosze INTEGER NOT NULL,
    wartosc_bilansowa_grosze INTEGER NOT NULL,
    -- Dodatnia: strata (więcej złotych zobowiązania), ujemna: zysk. Zero: nic do zaksięgowania,
    -- wycena zamyka pozycję i wtedy dekretów nie ma.
    roznica_grosze INTEGER NOT NULL,
    dekret_wyceny_id INTEGER REFERENCES dekret (id),
    dekret_odwrocenia_id INTEGER REFERENCES dekret (id),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rozrachunek_id, dzien),
    CHECK (wartosc_bilansowa_grosze - wartosc_ksiegi_grosze = roznica_grosze),
    CHECK (
        (roznica_grosze = 0 AND dekret_wyceny_id IS NULL AND dekret_odwrocenia_id IS NULL)
        OR (roznica_grosze <> 0 AND dekret_wyceny_id IS NOT NULL AND dekret_odwrocenia_id IS NOT NULL)
    )
);

CREATE TRIGGER trg_wycena_zobowiazania_entity_id
AFTER INSERT ON wycena_zobowiazania
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wycena_zobowiazania
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wyjątek jest wąski, jak w 0211, 0372 i 0414: wolno wpisać tylko pusty znacznik podmiotu,
-- reszta wiersza zostaje bez zmian.
CREATE TRIGGER trg_wycena_zobowiazania_bez_zmian
BEFORE UPDATE ON wycena_zobowiazania
WHEN NOT (
    OLD.entity_id = ''
    AND NEW.entity_id <> ''
    AND NEW.id IS OLD.id
    AND NEW.rozrachunek_id IS OLD.rozrachunek_id
    AND NEW.dzien IS OLD.dzien
    AND NEW.waluta IS OLD.waluta
    AND NEW.kwota_waluty IS OLD.kwota_waluty
    AND NEW.kurs IS OLD.kurs
    AND NEW.tabela_nbp IS OLD.tabela_nbp
    AND NEW.data_kursu IS OLD.data_kursu
    AND NEW.wartosc_ksiegi_grosze IS OLD.wartosc_ksiegi_grosze
    AND NEW.wartosc_bilansowa_grosze IS OLD.wartosc_bilansowa_grosze
    AND NEW.roznica_grosze IS OLD.roznica_grosze
    AND NEW.dekret_wyceny_id IS OLD.dekret_wyceny_id
    AND NEW.dekret_odwrocenia_id IS OLD.dekret_odwrocenia_id
)
BEGIN
    SELECT RAISE(ABORT, 'Wycena zobowiązania nie zmienia się: zostaje jako ślad tego, co wyceniono i kiedy.');
END;
