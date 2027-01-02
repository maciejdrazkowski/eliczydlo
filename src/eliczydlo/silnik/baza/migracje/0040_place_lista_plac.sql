-- Lista płac za miesiąc należności: nagłówek, pozycje osób, składniki, ewidencja, ekwiwalent i nieobecności 331.
-- Klasa DOKUMENT: robocza lista się zmienia, zatwierdzona nie. Korekta całości zastępuje listę przez `koryguje_id`.
-- Wyzwalacze nagłówka i pozycji na końcu pliku generuje `wyzwalacze()` z opisu w `klasy.py`.
CREATE TABLE lista_plac (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  miesiac_naleznosci TEXT NOT NULL CHECK (date(miesiac_naleznosci || '-01') IS miesiac_naleznosci || '-01'),  -- RRRR-MM
  data_wyplaty TEXT NOT NULL CHECK (date(data_wyplaty) IS data_wyplaty),
  numer TEXT,                                                      -- NULL = bez numeru
  nieobecnosci TEXT NOT NULL CHECK (nieobecnosci IN ('brak', 'wystepuja')),
  dodatkowa INTEGER NOT NULL CHECK (dodatkowa IN (0, 1)),
  data_przekazania_ppk TEXT CHECK (data_przekazania_ppk IS NULL OR date(data_przekazania_ppk) IS data_przekazania_ppk),  -- NULL = nie przekazano
  kpir_wpis_pracownikow_id INTEGER REFERENCES kpir_wpis (id),      -- NULL = wynagrodzenia nie trafiają do KPiR
  kpir_wpis_umow_id INTEGER REFERENCES kpir_wpis (id),             -- NULL, chyba że lista jest przeniesiona
  koryguje_id INTEGER REFERENCES lista_plac (id),                  -- NULL = lista pierwotna
  powod_korekty TEXT,
  zatwierdzono TEXT,                                               -- NULL = robocza
  utworzono TEXT NOT NULL,
  CHECK (substr(data_wyplaty, 1, 7) >= miesiac_naleznosci),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;

-- Pozycja osoby na liście: jedna na parę listy i umowy. Kwoty idą do `lista_plac_skladnik`.
CREATE TABLE lista_plac_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),  -- id pierwszego okna umowy, czyli `umowa_nr`
  osoba_id INTEGER NOT NULL REFERENCES osoba (id),
  rodzaj_umowy TEXT CHECK (rodzaj_umowy IN ('umowa_o_prace', 'umowa_zlecenia', 'powolanie', 'umowa_o_dzielo')),  -- NULL tylko w wierszu przeniesionym
  stawka_umowy TEXT,
  rodzaj_podatku TEXT CHECK (rodzaj_podatku IN ('zaliczka', 'ryczalt_art_30', 'ryczalt_art_29')),  -- NULL = nie dotyczy
  kod_tytulu TEXT CHECK (kod_tytulu IS NULL OR length(kod_tytulu) = 4),
  kod_prawa TEXT CHECK (kod_prawa IN ('0', '1', '2')),
  kod_niepelnosprawnosci TEXT CHECK (kod_niepelnosprawnosci IN ('0', '1', '2', '3', '4')),
  wymiar_licznik INTEGER,                                          -- NULL = umowa bez wymiaru
  wymiar_mianownik INTEGER,
  kraj_rezydencji TEXT,                                            -- NULL = rezydent Polski albo wiersz przeniesiony
  tytul_obcy TEXT NOT NULL CHECK (tytul_obcy IN ('brak', 'etat', 'wczesniejsze_zlecenie', 'dzialalnosc', 'zasilek_macierzynski')),
  dzialalnosc_ulgowa INTEGER NOT NULL CHECK (dzialalnosc_ulgowa IN (0, 1)),
  dzialalnosc_wczesniejsza INTEGER CHECK (dzialalnosc_wczesniejsza IN (0, 1)),  -- NULL = brak odpowiedzi
  stawka_miesieczna INTEGER NOT NULL CHECK (stawka_miesieczna IN (0, 1)),
  dobrowolne_er INTEGER NOT NULL CHECK (dobrowolne_er IN (0, 1)),
  punkt_zwolnienia TEXT CHECK (punkt_zwolnienia IN ('mlodzi_148', 'powrot_152', 'rodzina_153', 'senior_154')),  -- NULL = brak zwolnienia
  przekroczono_limit INTEGER CHECK (przekroczono_limit IN (0, 1)),
  zwolniona_fp INTEGER CHECK (zwolniona_fp IN (0, 1)),
  wylaczenie_stawki INTEGER NOT NULL CHECK (wylaczenie_stawki IN (0, 1)),
  godziny TEXT,
  data_rachunku TEXT CHECK (data_rachunku IS NULL OR date(data_rachunku) IS data_rachunku),
  stan_zatwierdzonych TEXT,
  obliczenie_skladek_id INTEGER REFERENCES obliczenie_zapisane (id),
  obliczenie_podatku_id INTEGER REFERENCES obliczenie_zapisane (id),
  obliczenie_pozycji_id INTEGER REFERENCES obliczenie_zapisane (id),
  utworzono TEXT NOT NULL,
  UNIQUE (lista_plac_id, umowa_placowa_id)
) STRICT;

-- Składnik pozycji w groszach. Brak wiersza znaczy, że składnika nie podano, a nie zero.
CREATE TABLE lista_plac_skladnik (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
  pozycja_id INTEGER NOT NULL REFERENCES lista_plac_pozycja (id),
  skladnik TEXT NOT NULL CHECK (skladnik IN ('brutto', 'zmienne', 'ekwiwalent', 'natura', 'przychod_autorski', 'ppk_przychod', 'wynagrodzenie_chorobowe', 'zasilki', 'podstawa_skladek', 'podstawa_er', 'podstawa_chorobowa', 'podstawa_wypadkowa', 'podstawa_zdrowotna', 'podstawa_do_progu', 'podstawa_innego_tytulu', 'podstawa_er_inni', 'podstawa_fp_inni', 'wynagrodzenie_ucznia', 'emerytalna_ubezpieczony', 'rentowa_ubezpieczony', 'chorobowa', 'zdrowotna', 'emerytalna_platnik', 'rentowa_platnik', 'wypadkowa', 'fp_fs', 'fgsp', 'fep', 'kup', 'kup_autorski', 'skladki_opodatkowane', 'skladki_zwolnione', 'zwolnione_wynagrodzenie', 'zwolniony_zasilek', 'dochod', 'dochod_bez_zwolnienia', 'pomniejszenie', 'podatek', 'ppk_uczestnik', 'ppk_pracodawca', 'netto', 'naleznosc_od_osoby', 'koszt_pracodawcy')),
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (pozycja_id, skladnik)
) STRICT;

-- Ekwiwalent za urlop: dokładnie jedno z `dni` (przeniesione wiersze) i `godziny` (pozostałe) jest podane.
CREATE TABLE lista_plac_ekwiwalent (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  dni INTEGER,
  godziny TEXT,
  norma_dobowa TEXT,                                               -- NULL = nie dotyczy
  wspolczynnik TEXT,                                               -- NULL = nie dotyczy
  podstawa_gr INTEGER,                                             -- NULL = nie dotyczy; zaokrąglona do grosza
  w_tym_kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (lista_plac_id, umowa_placowa_id),
  CHECK ((dni IS NOT NULL) <> (godziny IS NOT NULL AND godziny <> ''))
) STRICT;

-- Godziny i dni przepracowane oraz wymiarowe dla umowy na liście. Zapis zastępuje poprzedni wiersz.
CREATE TABLE lista_plac_ewidencja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  godziny_przepracowane TEXT NOT NULL,
  godziny_wymiaru TEXT NOT NULL,
  dni_przepracowane INTEGER,                                       -- NULL = nie podano
  dni_wymiaru INTEGER,                                             -- NULL = nie podano
  utworzono TEXT NOT NULL,
  UNIQUE (lista_plac_id, umowa_placowa_id)
) STRICT;

-- Nieobecność z kodem 331 na liście, w groszach. Podstawa wymiaru może być nieznana.
CREATE TABLE lista_plac_nieobecnosc (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lista_plac_id INTEGER NOT NULL REFERENCES lista_plac (id),
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  kod_swiadczenia TEXT NOT NULL CHECK (kod_swiadczenia IN ('331')),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  liczba_dni INTEGER NOT NULL CHECK (liczba_dni BETWEEN 1 AND 999),
  w_tym_kwota_gr INTEGER NOT NULL,
  podstawa_wymiaru_gr INTEGER,                                     -- NULL = nie podano
  utworzono TEXT NOT NULL
) STRICT;

CREATE TRIGGER trg_lista_plac_dopinane_data_przekazania_ppk BEFORE UPDATE OF data_przekazania_ppk ON lista_plac
WHEN OLD.data_przekazania_ppk IS NOT NULL AND NEW.data_przekazania_ppk IS NOT OLD.data_przekazania_ppk
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_dopinane_kpir_wpis_pracownikow_id BEFORE UPDATE OF kpir_wpis_pracownikow_id ON lista_plac
WHEN OLD.kpir_wpis_pracownikow_id IS NOT NULL AND NEW.kpir_wpis_pracownikow_id IS NOT OLD.kpir_wpis_pracownikow_id
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_lista_plac_dopinane_kpir_wpis_umow_id BEFORE UPDATE OF kpir_wpis_umow_id ON lista_plac
WHEN OLD.kpir_wpis_umow_id IS NOT NULL AND NEW.kpir_wpis_umow_id IS NOT OLD.kpir_wpis_umow_id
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
