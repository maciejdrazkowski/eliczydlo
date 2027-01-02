-- Dekret księgi handlowej: nagłówek, zapisy po stronach Wn i Ma, kurs waluty i uzupełnienie dowodu.
-- Storno odwraca zapis do zera, poprawka idzie przez `koryguje_id`. Zapis zatwierdzony się nie zmienia.
CREATE TABLE dekret (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  okres_obrotowy_id INTEGER NOT NULL REFERENCES okres_obrotowy (id),
  numer INTEGER,                                                   -- NULL tylko w roboczym
  data_operacji TEXT NOT NULL CHECK (date(data_operacji) IS data_operacji),
  data_ujecia TEXT NOT NULL CHECK (date(data_ujecia) IS data_ujecia AND data_ujecia >= data_operacji),
  data_zaksiegowania TEXT NOT NULL CHECK (date(data_zaksiegowania) IS data_zaksiegowania),  -- dzień wpisania do ksiąg
  rodzaj_dowodu TEXT CHECK (rodzaj_dowodu IN ('ZEWNETRZNY_OBCY','ZEWNETRZNY_WLASNY','WEWNETRZNY','ZBIORCZY','KORYGUJACY','ZASTEPCZY','ROZLICZENIOWY')),  -- NULL = przeniesiony bez rodzaju
  numer_dowodu TEXT,                                               -- NULL = przeniesiony bez numeru
  data_dowodu TEXT CHECK (data_dowodu IS NULL OR date(data_dowodu) IS data_dowodu),  -- NULL = jak data operacji
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  osoba_odpowiedzialna TEXT,                                       -- NULL = przeniesiony bez osoby
  uzasadnienie_braku TEXT,                                         -- NULL = nie dotyczy
  dowody_zrodlowe TEXT,                                            -- NULL = nie dotyczy; wykaz: jeden numer w linii
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('RECZNY','MODUL','BILANS_OTWARCIA','PRZENIESIENIE_WYNIKU','ROZLICZENIE_W_CZASIE')),
  dokument_id INTEGER REFERENCES dokument (id),                    -- NULL = dowodu nie ma w kartotece
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES dekret (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  UNIQUE (okres_obrotowy_id, numer),
  CHECK (zatwierdzono IS NULL OR numer IS NOT NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_dekret_storno ON dekret (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE INDEX ix_dekret_ujecie ON dekret (data_ujecia, numer);

-- Zapis: jedna strona jednego konta. Kwota w groszach, bez zera. Pozycje dekretu nie mają własnych wyzwalaczy.
CREATE TABLE zapis (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dekret_id INTEGER NOT NULL REFERENCES dekret (id),
  lp INTEGER NOT NULL,
  konto_id INTEGER NOT NULL REFERENCES konto (id),
  strona TEXT NOT NULL CHECK (strona IN ('WN','MA')),
  kwota_gr INTEGER NOT NULL CHECK (kwota_gr <> 0),
  waluta TEXT,
  kwota_wal TEXT,
  opis TEXT,
  utworzono TEXT NOT NULL,
  UNIQUE (dekret_id, lp),
  CHECK ((waluta IS NULL) = (kwota_wal IS NULL))) STRICT;
CREATE INDEX ix_zapis_konto ON zapis (konto_id);

-- Kurs waluty dekretu. Wiersz powstaje razem z dekretem, a przy storno kopiuje się do storna.
CREATE TABLE dekret_kurs_waluty (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dekret_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id),
  waluta TEXT NOT NULL CHECK (length(waluta) = 3 AND waluta <> 'PLN'),
  kurs TEXT NOT NULL,
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  tabela TEXT,                                                     -- NULL = kurs spoza tabeli NBP
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('DOWOD','NBP','BANK')),
  netto_wal TEXT,                                                  -- tylko wiersze przeniesione; NULL = kwoty są w zapisach
  vat_wal TEXT,
  utworzono TEXT NOT NULL) STRICT;

-- Dane dowodu dopisane raz, gdy dekret przeniesiony ich nie miał. Odczyt łączy je z nagłówkiem.
CREATE TABLE dekret_uzupelnienie_dowodu (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dekret_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id),
  numer_dowodu TEXT, data_dowodu TEXT, rodzaj_dowodu TEXT, osoba TEXT NOT NULL, utworzono TEXT NOT NULL,
  CHECK (numer_dowodu IS NOT NULL OR data_dowodu IS NOT NULL OR rodzaj_dowodu IS NOT NULL)) STRICT;

-- Kolumny dekretu w tabelach dokumentów. NULL w `wplata` znaczy wpłatę poza księgami handlowymi.
ALTER TABLE wplata ADD COLUMN dekret_id INTEGER REFERENCES dekret (id);
ALTER TABLE wplata ADD COLUMN okres_obrotowy_id INTEGER REFERENCES okres_obrotowy (id);
ALTER TABLE lista_plac ADD COLUMN dekret_id INTEGER REFERENCES dekret (id);

-- Wyzwalacze tabel dekretu i tabel zmienianych ALTER-em: wynik wyzwalacze() z klasy.
DROP TRIGGER trg_lista_plac_dopinane_data_przekazania_ppk;
DROP TRIGGER trg_lista_plac_dopinane_kpir_wpis_pracownikow_id;
DROP TRIGGER trg_lista_plac_dopinane_kpir_wpis_umow_id;
DROP TRIGGER trg_lista_plac_ekwiwalent_usun;
DROP TRIGGER trg_lista_plac_ekwiwalent_wstaw;
DROP TRIGGER trg_lista_plac_ekwiwalent_zmiana;
DROP TRIGGER trg_lista_plac_ewidencja_usun;
DROP TRIGGER trg_lista_plac_ewidencja_wstaw;
DROP TRIGGER trg_lista_plac_ewidencja_zmiana;
DROP TRIGGER trg_lista_plac_nieobecnosc_usun;
DROP TRIGGER trg_lista_plac_nieobecnosc_wstaw;
DROP TRIGGER trg_lista_plac_nieobecnosc_zmiana;
DROP TRIGGER trg_lista_plac_podmiana_wstaw;
DROP TRIGGER trg_lista_plac_podmiana_zmiana;
DROP TRIGGER trg_lista_plac_pozycja_usun;
DROP TRIGGER trg_lista_plac_pozycja_wstaw;
DROP TRIGGER trg_lista_plac_pozycja_zmiana;
DROP TRIGGER trg_lista_plac_pusty;
DROP TRIGGER trg_lista_plac_skladnik_usun;
DROP TRIGGER trg_lista_plac_skladnik_wstaw;
DROP TRIGGER trg_lista_plac_skladnik_zmiana;
DROP TRIGGER trg_lista_plac_usun;
DROP TRIGGER trg_lista_plac_wstaw;
DROP TRIGGER trg_lista_plac_zmiana;
DROP TRIGGER trg_wplata_czynny;
DROP TRIGGER trg_wplata_dopinane_dokument_id;
DROP TRIGGER trg_wplata_dopinane_pewnosc;
DROP TRIGGER trg_wplata_dopinane_wyciag_pozycja_id;
DROP TRIGGER trg_wplata_podmiana_wstaw;
DROP TRIGGER trg_wplata_podmiana_zmiana;
DROP TRIGGER trg_wplata_storno;
DROP TRIGGER trg_wplata_usun;
DROP TRIGGER trg_wplata_zmiana;
-- WYZWALACZE-START
CREATE TRIGGER trg_dekret_zmiana BEFORE UPDATE ON dekret
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.okres_obrotowy_id IS NOT OLD.okres_obrotowy_id OR NEW.numer IS NOT OLD.numer OR NEW.data_operacji IS NOT OLD.data_operacji OR NEW.data_ujecia IS NOT OLD.data_ujecia OR NEW.data_zaksiegowania IS NOT OLD.data_zaksiegowania OR NEW.rodzaj_dowodu IS NOT OLD.rodzaj_dowodu OR NEW.numer_dowodu IS NOT OLD.numer_dowodu OR NEW.data_dowodu IS NOT OLD.data_dowodu OR NEW.opis IS NOT OLD.opis OR NEW.osoba_odpowiedzialna IS NOT OLD.osoba_odpowiedzialna OR NEW.uzasadnienie_braku IS NOT OLD.uzasadnienie_braku OR NEW.dowody_zrodlowe IS NOT OLD.dowody_zrodlowe OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.dokument_id IS NOT OLD.dokument_id OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego zapisu nie zmienia się. Popraw go storno.'); END;
CREATE TRIGGER trg_dekret_usun BEFORE DELETE ON dekret
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego wpisu nie usuwa się. Popraw go storno.'); END;
CREATE TRIGGER trg_dekret_wstaw BEFORE INSERT ON dekret
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_zapis_wstaw BEFORE INSERT ON zapis
WHEN EXISTS (SELECT 1 FROM dekret h WHERE h.id = NEW.dekret_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_zapis_zmiana BEFORE UPDATE ON zapis
WHEN EXISTS (SELECT 1 FROM dekret h WHERE h.id = OLD.dekret_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM dekret h WHERE h.id = NEW.dekret_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_zapis_usun BEFORE DELETE ON zapis
WHEN EXISTS (SELECT 1 FROM dekret h WHERE h.id = OLD.dekret_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_dekret_storno BEFORE UPDATE OF zatwierdzono ON dekret
WHEN NEW.zatwierdzono IS NOT NULL AND NEW.rodzaj_zapisu = 'storno' AND (
  NOT EXISTS (SELECT 1 FROM dekret o WHERE o.id = NEW.koryguje_id AND o.zatwierdzono IS NOT NULL AND o.rodzaj_zapisu <> 'storno')
  OR EXISTS (SELECT 1 FROM zapis WHERE dekret_id IN (NEW.id, NEW.koryguje_id) GROUP BY konto_id, strona HAVING SUM(kwota_gr) <> 0))
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zatwierdzonego zapisu do zera.'); END;
CREATE TRIGGER trg_dekret_pusty BEFORE UPDATE OF zatwierdzono ON dekret
WHEN NEW.zatwierdzono IS NOT NULL AND NOT EXISTS (SELECT 1 FROM zapis x WHERE x.dekret_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_pusty|Zapisu bez pozycji nie zatwierdza się.'); END;
CREATE TRIGGER trg_dekret_bilans BEFORE UPDATE OF zatwierdzono ON dekret
WHEN NEW.zatwierdzono IS NOT NULL AND (SELECT COALESCE(SUM(CASE WHEN kolumna = 'WN' THEN kwota_gr WHEN kolumna = 'MA' THEN -kwota_gr END), 0) FROM zapis WHERE dekret_id = NEW.id) <> 0
BEGIN SELECT RAISE(ABORT, 'baza.bilans|Suma WN różni się od MA.'); END;
CREATE TRIGGER trg_dekret_podmiana_wstaw BEFORE INSERT ON dekret
WHEN EXISTS (SELECT 1 FROM dekret p WHERE (p.id = NEW.id OR (p.okres_obrotowy_id = NEW.okres_obrotowy_id AND p.numer = NEW.numer) OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_podmiana_zmiana BEFORE UPDATE ON dekret
WHEN EXISTS (SELECT 1 FROM dekret p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.okres_obrotowy_id = NEW.okres_obrotowy_id AND p.numer = NEW.numer) OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_zamkniety BEFORE UPDATE OF zatwierdzono ON dekret
WHEN NEW.zatwierdzono IS NOT NULL AND EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('handlowe') AND z.cofa_id IS NULL
    AND NEW.data_ujecia BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_dekret_kurs_waluty_zmiana BEFORE UPDATE ON dekret_kurs_waluty
WHEN NEW.id IS NOT OLD.id OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.waluta IS NOT OLD.waluta OR NEW.kurs IS NOT OLD.kurs OR NEW.dzien IS NOT OLD.dzien OR NEW.tabela IS NOT OLD.tabela OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.netto_wal IS NOT OLD.netto_wal OR NEW.vat_wal IS NOT OLD.vat_wal OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_kurs_waluty_usun BEFORE DELETE ON dekret_kurs_waluty
WHEN EXISTS (SELECT 1 FROM dekret h WHERE h.id = OLD.dekret_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego wpisu nie usuwa się. Popraw go storno.'); END;
CREATE TRIGGER trg_dekret_kurs_waluty_podmiana_wstaw BEFORE INSERT ON dekret_kurs_waluty
WHEN EXISTS (SELECT 1 FROM dekret_kurs_waluty p WHERE (p.id = NEW.id OR (p.dekret_id = NEW.dekret_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_kurs_waluty_podmiana_zmiana BEFORE UPDATE ON dekret_kurs_waluty
WHEN EXISTS (SELECT 1 FROM dekret_kurs_waluty p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.dekret_id = NEW.dekret_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_uzupelnienie_dowodu_zmiana BEFORE UPDATE ON dekret_uzupelnienie_dowodu
WHEN NEW.id IS NOT OLD.id OR NEW.dekret_id IS NOT OLD.dekret_id OR NEW.numer_dowodu IS NOT OLD.numer_dowodu OR NEW.data_dowodu IS NOT OLD.data_dowodu OR NEW.rodzaj_dowodu IS NOT OLD.rodzaj_dowodu OR NEW.osoba IS NOT OLD.osoba OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_uzupelnienie_dowodu_usun BEFORE DELETE ON dekret_uzupelnienie_dowodu
WHEN EXISTS (SELECT 1 FROM dekret h WHERE h.id = OLD.dekret_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego wpisu nie usuwa się. Popraw go storno.'); END;
CREATE TRIGGER trg_dekret_uzupelnienie_dowodu_podmiana_wstaw BEFORE INSERT ON dekret_uzupelnienie_dowodu
WHEN EXISTS (SELECT 1 FROM dekret_uzupelnienie_dowodu p WHERE (p.id = NEW.id OR (p.dekret_id = NEW.dekret_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_dekret_uzupelnienie_dowodu_podmiana_zmiana BEFORE UPDATE ON dekret_uzupelnienie_dowodu
WHEN EXISTS (SELECT 1 FROM dekret_uzupelnienie_dowodu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.dekret_id = NEW.dekret_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_dopinane_wyciag_pozycja_id BEFORE UPDATE OF wyciag_pozycja_id ON wplata
WHEN OLD.wyciag_pozycja_id IS NOT NULL AND NEW.wyciag_pozycja_id IS NOT OLD.wyciag_pozycja_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_pewnosc BEFORE UPDATE OF pewnosc ON wplata
WHEN OLD.pewnosc IS NOT NULL AND NEW.pewnosc IS NOT OLD.pewnosc
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_dokument_id BEFORE UPDATE OF dokument_id ON wplata
WHEN OLD.dokument_id IS NOT NULL AND NEW.dokument_id IS NOT OLD.dokument_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_dopinane_dekret_id BEFORE UPDATE OF dekret_id ON wplata
WHEN OLD.dekret_id IS NOT NULL AND NEW.dekret_id IS NOT OLD.dekret_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_wplata_zmiana BEFORE UPDATE ON wplata
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.okres IS NOT OLD.okres OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.uwagi IS NOT OLD.uwagi OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.osoba_id IS NOT OLD.osoba_id OR NEW.okres_obrotowy_id IS NOT OLD.okres_obrotowy_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_usun BEFORE DELETE ON wplata
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wplata_storno BEFORE INSERT ON wplata
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM wplata o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_wplata_podmiana_wstaw BEFORE INSERT ON wplata
WHEN EXISTS (SELECT 1 FROM wplata p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_podmiana_zmiana BEFORE UPDATE ON wplata
WHEN EXISTS (SELECT 1 FROM wplata p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wplata_czynny BEFORE INSERT ON wplata
WHEN NEW.rodzaj_zapisu <> 'storno' AND NEW.wyciag_pozycja_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM wplata s WHERE s.wyciag_pozycja_id IS NEW.wyciag_pozycja_id AND s.rodzaj IS NEW.rodzaj AND s.okres IS NEW.okres AND s.osoba_id IS NEW.osoba_id AND s.wyciag_pozycja_id IS NOT NULL AND s.rodzaj_zapisu <> 'storno'
    AND NOT EXISTS (SELECT 1 FROM wplata c WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno'))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
CREATE TRIGGER trg_lista_plac_dopinane_data_przekazania_ppk BEFORE UPDATE OF data_przekazania_ppk ON lista_plac
WHEN OLD.data_przekazania_ppk IS NOT NULL AND NEW.data_przekazania_ppk IS NOT OLD.data_przekazania_ppk
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_dopinane_kpir_wpis_pracownikow_id BEFORE UPDATE OF kpir_wpis_pracownikow_id ON lista_plac
WHEN OLD.kpir_wpis_pracownikow_id IS NOT NULL AND NEW.kpir_wpis_pracownikow_id IS NOT OLD.kpir_wpis_pracownikow_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_dopinane_kpir_wpis_umow_id BEFORE UPDATE OF kpir_wpis_umow_id ON lista_plac
WHEN OLD.kpir_wpis_umow_id IS NOT NULL AND NEW.kpir_wpis_umow_id IS NOT OLD.kpir_wpis_umow_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_dopinane_dekret_id BEFORE UPDATE OF dekret_id ON lista_plac
WHEN OLD.dekret_id IS NOT NULL AND NEW.dekret_id IS NOT OLD.dekret_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_zmiana BEFORE UPDATE ON lista_plac
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.miesiac_naleznosci IS NOT OLD.miesiac_naleznosci OR NEW.data_wyplaty IS NOT OLD.data_wyplaty OR NEW.numer IS NOT OLD.numer OR NEW.nieobecnosci IS NOT OLD.nieobecnosci OR NEW.dodatkowa IS NOT OLD.dodatkowa OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_lista_plac_usun BEFORE DELETE ON lista_plac
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_lista_plac_wstaw BEFORE INSERT ON lista_plac
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_lista_plac_pozycja_wstaw BEFORE INSERT ON lista_plac_pozycja
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_pozycja_zmiana BEFORE UPDATE ON lista_plac_pozycja
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_pozycja_usun BEFORE DELETE ON lista_plac_pozycja
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_skladnik_wstaw BEFORE INSERT ON lista_plac_skladnik
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_skladnik_zmiana BEFORE UPDATE ON lista_plac_skladnik
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_skladnik_usun BEFORE DELETE ON lista_plac_skladnik
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_ekwiwalent_wstaw BEFORE INSERT ON lista_plac_ekwiwalent
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_ekwiwalent_zmiana BEFORE UPDATE ON lista_plac_ekwiwalent
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_ekwiwalent_usun BEFORE DELETE ON lista_plac_ekwiwalent
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_ewidencja_wstaw BEFORE INSERT ON lista_plac_ewidencja
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_ewidencja_zmiana BEFORE UPDATE ON lista_plac_ewidencja
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_ewidencja_usun BEFORE DELETE ON lista_plac_ewidencja
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_nieobecnosc_wstaw BEFORE INSERT ON lista_plac_nieobecnosc
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_nieobecnosc_zmiana BEFORE UPDATE ON lista_plac_nieobecnosc
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL) OR EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = NEW.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_nieobecnosc_usun BEFORE DELETE ON lista_plac_nieobecnosc
WHEN EXISTS (SELECT 1 FROM lista_plac h WHERE h.id = OLD.lista_plac_id AND h.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Składnika zatwierdzonego zapisu nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_pusty BEFORE UPDATE OF zatwierdzono ON lista_plac
WHEN NEW.zatwierdzono IS NOT NULL AND NOT EXISTS (SELECT 1 FROM lista_plac_pozycja x WHERE x.lista_plac_id = NEW.id) AND NOT EXISTS (SELECT 1 FROM lista_plac_skladnik x WHERE x.lista_plac_id = NEW.id) AND NOT EXISTS (SELECT 1 FROM lista_plac_ekwiwalent x WHERE x.lista_plac_id = NEW.id) AND NOT EXISTS (SELECT 1 FROM lista_plac_ewidencja x WHERE x.lista_plac_id = NEW.id) AND NOT EXISTS (SELECT 1 FROM lista_plac_nieobecnosc x WHERE x.lista_plac_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_pusty|Zapisu bez pozycji nie zatwierdza się.'); END;
CREATE TRIGGER trg_lista_plac_podmiana_wstaw BEFORE INSERT ON lista_plac
WHEN EXISTS (SELECT 1 FROM lista_plac p WHERE (p.id = NEW.id) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_lista_plac_podmiana_zmiana BEFORE UPDATE ON lista_plac
WHEN EXISTS (SELECT 1 FROM lista_plac p WHERE p.id <> OLD.id AND (p.id = NEW.id) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
