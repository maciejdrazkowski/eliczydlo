-- Wycena pozycji walutowej na dzień bilansowy: rozrachunek albo rachunek walutowy, kurs NBP i dekrety wyceny i odwrócenia.
-- Skutek dodatni to zysk, ujemny strata. Dekrety są oba puste tylko przy skutku zerowym. Cofnięcie to wiersz z `cofa_id`.
CREATE TABLE wycena_zobowiazania (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rozrachunek_id INTEGER REFERENCES rozrachunek (id),
  konto TEXT,
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  waluta TEXT NOT NULL CHECK (length(waluta) = 3),
  kwota_wal TEXT NOT NULL,
  kurs TEXT NOT NULL,
  tabela_nbp TEXT NOT NULL,
  data_kursu TEXT NOT NULL CHECK (date(data_kursu) IS data_kursu),
  wartosc_ksiegowa_gr INTEGER NOT NULL,
  wartosc_bilansowa_gr INTEGER NOT NULL,
  skutek_gr INTEGER NOT NULL,
  dekret_wyceny_id INTEGER REFERENCES dekret (id),
  dekret_odwrocenia_id INTEGER REFERENCES dekret (id),
  cofa_id INTEGER UNIQUE REFERENCES wycena_zobowiazania (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rozrachunek_id IS NULL) <> (konto IS NULL)),
  CHECK ((dekret_wyceny_id IS NULL) = (dekret_odwrocenia_id IS NULL)),
  CHECK ((dekret_wyceny_id IS NULL) = (skutek_gr = 0)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

-- Wyzwalacze wzorców: klucz czynny, zamknięty okres, cofnięcie i zapis niezgodny z opisem.
CREATE TRIGGER trg_wycena_zobowiazania_zmiana BEFORE UPDATE ON wycena_zobowiazania
WHEN NEW.id IS NOT OLD.id OR NEW.rozrachunek_id IS NOT OLD.rozrachunek_id OR NEW.konto IS NOT OLD.konto OR NEW.dzien IS NOT OLD.dzien OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.kurs IS NOT OLD.kurs OR NEW.tabela_nbp IS NOT OLD.tabela_nbp OR NEW.data_kursu IS NOT OLD.data_kursu OR NEW.wartosc_ksiegowa_gr IS NOT OLD.wartosc_ksiegowa_gr OR NEW.wartosc_bilansowa_gr IS NOT OLD.wartosc_bilansowa_gr OR NEW.skutek_gr IS NOT OLD.skutek_gr OR NEW.dekret_wyceny_id IS NOT OLD.dekret_wyceny_id OR NEW.dekret_odwrocenia_id IS NOT OLD.dekret_odwrocenia_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wycena_zobowiazania_usun BEFORE DELETE ON wycena_zobowiazania
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wycena_zobowiazania_podmiana_wstaw BEFORE INSERT ON wycena_zobowiazania
WHEN EXISTS (SELECT 1 FROM wycena_zobowiazania p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wycena_zobowiazania_podmiana_zmiana BEFORE UPDATE ON wycena_zobowiazania
WHEN EXISTS (SELECT 1 FROM wycena_zobowiazania p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wycena_zobowiazania_cofa BEFORE INSERT ON wycena_zobowiazania
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM wycena_zobowiazania o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_wycena_zobowiazania_zamkniety BEFORE INSERT ON wycena_zobowiazania
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('handlowe') AND z.cofa_id IS NULL
    AND NEW.dzien BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_wycena_zobowiazania_czynny BEFORE INSERT ON wycena_zobowiazania
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM wycena_zobowiazania s WHERE s.rozrachunek_id IS NEW.rozrachunek_id AND s.konto IS NEW.konto AND s.dzien IS NEW.dzien AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM wycena_zobowiazania c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
