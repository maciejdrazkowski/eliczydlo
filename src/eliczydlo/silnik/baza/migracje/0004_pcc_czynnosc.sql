-- Czynności cywilnoprawne PCC. Cofnięcie to osobny wiersz z `cofa_id`, a wiersz cofany zostaje.
CREATE TABLE czynnosc_cywilnoprawna (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (trim(rodzaj) <> ''),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  wartosc_gr INTEGER NOT NULL CHECK (wartosc_gr > 0),
  pozyczkodawca TEXT,                                    -- NULL = nie dotyczy zakupu
  oprocentowana INTEGER CHECK (oprocentowana IN (0,1)),  -- NULL = nie dotyczy zakupu
  forma_umowy TEXT,                                      -- NULL = nie dotyczy zakupu
  oplaty_gr INTEGER,                                     -- NULL = nie dotyczy zakupu
  rodzaj_zmiany TEXT,                                    -- NULL = nie dotyczy zmiany umowy spółki
  czas_uzywania TEXT,                                    -- NULL = nie dotyczy nieodpłatnego używania
  czesc_zwolniona_gr INTEGER CHECK (czesc_zwolniona_gr >= 0),  -- NULL = nie dotyczy podwyższenia kapitału
  dzien_umowy TEXT CHECK (dzien_umowy IS NULL OR date(dzien_umowy) IS dzien_umowy),  -- NULL = nie dotyczy pożyczki ujawnionej
  wczesniej_gr INTEGER CHECK (wczesniej_gr >= 0),        -- NULL = nie dotyczy pożyczki zaciągniętej od osoby z I grupy
  akt_notarialny INTEGER CHECK (akt_notarialny IN (0,1)),  -- NULL = nie pytano
  osoba_z_art_4a INTEGER CHECK (osoba_z_art_4a IN (0,1)),  -- NULL = nie pytano
  pieniadze_na_rachunek INTEGER CHECK (pieniadze_na_rachunek IN (0,1)),  -- NULL = nie pytano
  deklaracja TEXT,                                       -- NULL = nie pytano, PCC-3 przy pożyczce od najbliższej rodziny
  podatek_zaplacony INTEGER CHECK (podatek_zaplacony IN (0,1)),  -- NULL = nie pytano, tylko pożyczka ujawniona
  przewidziane_w_umowie INTEGER CHECK (przewidziane_w_umowie IN (0,1)),  -- NULL = nie pytano, tylko podwyższenie w formie pisemnej (art. 257 § 3 KSH)
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),  -- NULL = przeniesiona bez śladu albo cofnięcie
  cofa_id INTEGER UNIQUE REFERENCES czynnosc_cywilnoprawna (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_czynnosc_cywilnoprawna_zmiana BEFORE UPDATE ON czynnosc_cywilnoprawna
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.dzien IS NOT OLD.dzien OR NEW.wartosc_gr IS NOT OLD.wartosc_gr OR NEW.pozyczkodawca IS NOT OLD.pozyczkodawca OR NEW.oprocentowana IS NOT OLD.oprocentowana OR NEW.forma_umowy IS NOT OLD.forma_umowy OR NEW.oplaty_gr IS NOT OLD.oplaty_gr OR NEW.rodzaj_zmiany IS NOT OLD.rodzaj_zmiany OR NEW.czas_uzywania IS NOT OLD.czas_uzywania OR NEW.czesc_zwolniona_gr IS NOT OLD.czesc_zwolniona_gr OR NEW.dzien_umowy IS NOT OLD.dzien_umowy OR NEW.wczesniej_gr IS NOT OLD.wczesniej_gr OR NEW.akt_notarialny IS NOT OLD.akt_notarialny OR NEW.osoba_z_art_4a IS NOT OLD.osoba_z_art_4a OR NEW.pieniadze_na_rachunek IS NOT OLD.pieniadze_na_rachunek OR NEW.deklaracja IS NOT OLD.deklaracja OR NEW.podatek_zaplacony IS NOT OLD.podatek_zaplacony OR NEW.przewidziane_w_umowie IS NOT OLD.przewidziane_w_umowie OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_czynnosc_cywilnoprawna_usun BEFORE DELETE ON czynnosc_cywilnoprawna
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_czynnosc_cywilnoprawna_podmiana_wstaw BEFORE INSERT ON czynnosc_cywilnoprawna
WHEN EXISTS (SELECT 1 FROM czynnosc_cywilnoprawna p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_czynnosc_cywilnoprawna_podmiana_zmiana BEFORE UPDATE ON czynnosc_cywilnoprawna
WHEN EXISTS (SELECT 1 FROM czynnosc_cywilnoprawna p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_czynnosc_cywilnoprawna_cofa BEFORE INSERT ON czynnosc_cywilnoprawna
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM czynnosc_cywilnoprawna o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Zbiorcza deklaracja PCC za miesiąc. Wybór to wiersz z miesiącem, cofnięcie to osobny wiersz z `cofa_id`, a wybór zostaje.
CREATE TABLE pcc_deklaracja_zbiorcza (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  miesiac TEXT NOT NULL CHECK (miesiac GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]'),
  cofa_id INTEGER UNIQUE REFERENCES pcc_deklaracja_zbiorcza (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))) STRICT;

CREATE TRIGGER trg_pcc_deklaracja_zbiorcza_zmiana BEFORE UPDATE ON pcc_deklaracja_zbiorcza
WHEN NEW.id IS NOT OLD.id OR NEW.miesiac IS NOT OLD.miesiac OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pcc_deklaracja_zbiorcza_usun BEFORE DELETE ON pcc_deklaracja_zbiorcza
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_pcc_deklaracja_zbiorcza_podmiana_wstaw BEFORE INSERT ON pcc_deklaracja_zbiorcza
WHEN EXISTS (SELECT 1 FROM pcc_deklaracja_zbiorcza p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pcc_deklaracja_zbiorcza_podmiana_zmiana BEFORE UPDATE ON pcc_deklaracja_zbiorcza
WHEN EXISTS (SELECT 1 FROM pcc_deklaracja_zbiorcza p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_pcc_deklaracja_zbiorcza_cofa BEFORE INSERT ON pcc_deklaracja_zbiorcza
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM pcc_deklaracja_zbiorcza o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;