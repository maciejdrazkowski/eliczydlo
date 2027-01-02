-- Informacje o schematach podatkowych (MDR), Ordynacja art. 86b, 86c i 86j. Dokument: pomyłkę poprawia korekta całości.
CREATE TABLE mdr_informacja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('schemat', 'stosowanie')),
  rola TEXT CHECK (rola IS NULL OR rola IN ('promotor', 'korzystajacy')),
  podstawa TEXT CHECK (podstawa IS NULL OR podstawa IN ('promotor_nie_wystepuje', 'nie_poinformowany', 'poinformowany_o_obowiazku')),
  data_zdarzenia TEXT CHECK (data_zdarzenia IS NULL OR date(data_zdarzenia) IS data_zdarzenia),
  poinformowano TEXT CHECK (poinformowano IS NULL OR date(poinformowano) IS poinformowano),
  rok INTEGER CHECK (rok IS NULL OR rok > 0),
  koniec_okresu TEXT CHECK (koniec_okresu IS NULL OR date(koniec_okresu) IS koniec_okresu),
  nsp TEXT CHECK (nsp IS NULL OR trim(nsp) <> ''),
  -- NULL znaczy, że korzyści nie było
  korzysc_gr INTEGER CHECK (korzysc_gr IS NULL OR korzysc_gr >= 0),
  korzysc_szacunkowa INTEGER NOT NULL DEFAULT 0 CHECK (korzysc_szacunkowa IN (0, 1)),
  transgraniczny INTEGER NOT NULL DEFAULT 0 CHECK (transgraniczny IN (0, 1)),
  zgloszony_przed_zmiana INTEGER NOT NULL DEFAULT 0 CHECK (zgloszony_przed_zmiana IN (0, 1)),
  przekazano TEXT CHECK (przekazano IS NULL OR date(przekazano) IS przekazano),
  potwierdzono TEXT CHECK (potwierdzono IS NULL OR date(potwierdzono) IS potwierdzono),
  wycofano TEXT CHECK (wycofano IS NULL OR date(wycofano) IS wycofano),
  powod_wycofania TEXT CHECK (powod_wycofania IS NULL OR trim(powod_wycofania) <> ''),
  koryguje_id INTEGER REFERENCES mdr_informacja (id),
  -- NULL to wpis roboczy; zatwierdzenie zapisuje dzień i od tej chwili wiersz jest chroniony
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  CHECK (
    (rodzaj = 'schemat' AND rola IS NOT NULL AND data_zdarzenia IS NOT NULL AND rok IS NULL AND koniec_okresu IS NULL
      AND korzysc_gr IS NULL AND ((rola = 'korzystajacy') = (podstawa IS NOT NULL)) AND (nsp IS NULL OR potwierdzono IS NOT NULL))
    OR (rodzaj = 'stosowanie' AND rok IS NOT NULL AND koniec_okresu IS NOT NULL AND nsp IS NOT NULL
      AND rola IS NULL AND podstawa IS NULL AND data_zdarzenia IS NULL AND poinformowano IS NULL)),
  CHECK ((poinformowano IS NOT NULL) = (podstawa IS 'poinformowany_o_obowiazku')),
  CHECK (potwierdzono IS NULL OR przekazano IS NOT NULL),
  CHECK (wycofano IS NULL OR przekazano IS NULL),
  CHECK ((wycofano IS NULL) = (powod_wycofania IS NULL))) STRICT;
-- Korekta całości: wpis da się poprawić tylko raz, bo kolejna poprawka zastępowałaby ten sam wiersz.
CREATE UNIQUE INDEX uq_mdr_informacja_korekta ON mdr_informacja (koryguje_id) WHERE koryguje_id IS NOT NULL;
-- Wyzwalacze z generatora wzorców bazy dla DOKUMENT z korektą całości.
CREATE TRIGGER trg_mdr_informacja_dopinane_przekazano BEFORE UPDATE OF przekazano ON mdr_informacja
WHEN OLD.przekazano IS NOT NULL AND NEW.przekazano IS NOT OLD.przekazano
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_mdr_informacja_dopinane_potwierdzono BEFORE UPDATE OF potwierdzono ON mdr_informacja
WHEN OLD.potwierdzono IS NOT NULL AND NEW.potwierdzono IS NOT OLD.potwierdzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_mdr_informacja_dopinane_nsp BEFORE UPDATE OF nsp ON mdr_informacja
WHEN OLD.nsp IS NOT NULL AND NEW.nsp IS NOT OLD.nsp
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_mdr_informacja_dopinane_wycofano BEFORE UPDATE OF wycofano ON mdr_informacja
WHEN OLD.wycofano IS NOT NULL AND NEW.wycofano IS NOT OLD.wycofano
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_mdr_informacja_dopinane_powod_wycofania BEFORE UPDATE OF powod_wycofania ON mdr_informacja
WHEN OLD.powod_wycofania IS NOT NULL AND NEW.powod_wycofania IS NOT OLD.powod_wycofania
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_mdr_informacja_zmiana BEFORE UPDATE ON mdr_informacja
WHEN OLD.zatwierdzono IS NOT NULL AND (NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.rola IS NOT OLD.rola OR NEW.podstawa IS NOT OLD.podstawa OR NEW.data_zdarzenia IS NOT OLD.data_zdarzenia OR NEW.poinformowano IS NOT OLD.poinformowano OR NEW.rok IS NOT OLD.rok OR NEW.koniec_okresu IS NOT OLD.koniec_okresu OR NEW.korzysc_gr IS NOT OLD.korzysc_gr OR NEW.korzysc_szacunkowa IS NOT OLD.korzysc_szacunkowa OR NEW.transgraniczny IS NOT OLD.transgraniczny OR NEW.zgloszony_przed_zmiana IS NOT OLD.zgloszony_przed_zmiana OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.utworzono IS NOT OLD.utworzono OR NEW.zatwierdzono IS NOT OLD.zatwierdzono)
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę.'); END;
CREATE TRIGGER trg_mdr_informacja_usun BEFORE DELETE ON mdr_informacja
WHEN OLD.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę.'); END;
CREATE TRIGGER trg_mdr_informacja_wstaw BEFORE INSERT ON mdr_informacja
WHEN NEW.zatwierdzono IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'baza.wstaw_roboczy|Nowy zapis powstaje roboczy. Zatwierdza się go osobno.'); END;
CREATE TRIGGER trg_mdr_informacja_podmiana_wstaw BEFORE INSERT ON mdr_informacja
WHEN EXISTS (SELECT 1 FROM mdr_informacja p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.koryguje_id IS NOT NULL AND NEW.koryguje_id IS NOT NULL)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_mdr_informacja_podmiana_zmiana BEFORE UPDATE ON mdr_informacja
WHEN EXISTS (SELECT 1 FROM mdr_informacja p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.koryguje_id IS NOT NULL AND NEW.koryguje_id IS NOT NULL)) AND p.zatwierdzono IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
