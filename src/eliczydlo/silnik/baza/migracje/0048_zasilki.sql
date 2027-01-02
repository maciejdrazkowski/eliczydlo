-- Zasiłki i przerwy w nieobecnościach: jedna tabela dla podstawy, wyrównania, RSA, DRA i PIT-11.
-- Klasa DECYZJA: wiersz nie zmienia się po wstawieniu, a cofnięcie to osobny wiersz z `cofa_id`.
-- Wyzwalacze na końcu pliku generuje `wyzwalacze()` z opisu w `klasy.py`.
CREATE TABLE zasilek_nieobecnosc (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  miesiac_naleznosci TEXT NOT NULL CHECK (date(miesiac_naleznosci || '-01') IS miesiac_naleznosci || '-01'),
  kod TEXT NOT NULL CHECK (kod IN ('111','121','122','131','151','152','311','312','313','314','315','319','325','327')),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do"),
  wyplaca TEXT CHECK (wyplaca IN ('platnik','zus')),                -- NULL: przerwa bez świadczenia
  dni INTEGER CHECK (dni BETWEEN 1 AND 31),                         -- NULL: przerwa, ZUS albo 315
  kwota_gr INTEGER CHECK (kwota_gr >= 0),                           -- NULL: przerwa, ZUS albo wpis przeniesiony bez kwoty
  w_tym_podwyzszenie_gr INTEGER CHECK (w_tym_podwyzszenie_gr >= 0),
  podstawa_wymiaru TEXT,                                            -- dokładny tekst dziesiętny, np. 4271.355
  data_wyplaty TEXT CHECK (date(data_wyplaty) IS data_wyplaty),     -- NULL: jeszcze nie wypłacono
  lista_plac_id INTEGER REFERENCES lista_plac (id),
  rodzaj_opieki TEXT CHECK (rodzaj_opieki IN ('dziecko_do_8','chore_dziecko_do_14','dziecko_niepelnosprawne_2a','dziecko_niepelnosprawne_2b','inny_czlonek')),
  przyczyna TEXT CHECK (przyczyna IN ('choroba','ciaza','dawca','wypadek_w_drodze','wypadek_przy_pracy','gruzlica')),
  drugi_rodzic INTEGER CHECK (drugi_rodzic IN (0,1)),
  wniosek_30a_data TEXT,
  data_porodu TEXT,
  urodzenie_dziecka TEXT,
  inni_moga_zapewnic_opieke INTEGER CHECK (inni_moga_zapewnic_opieke IN (0,1)),
  wymiar_pracy TEXT,
  zasilek_bezrobotnej_gr INTEGER,
  rodzicielski_w_pierwszym_roku INTEGER CHECK (rodzicielski_w_pierwszym_roku IN (0,1)),
  przeniesione INTEGER NOT NULL DEFAULT 0 CHECK (przeniesione IN (0,1)),
  -- Kolumny poniżej wypełniają się tylko w wierszach przeniesionych, w nowych są NULL.
  pobiera_wynagrodzenie INTEGER CHECK (pobiera_wynagrodzenie IN (0,1)),
  wariant_wniosku TEXT CHECK (wariant_wniosku IN ('standard','art_30a')),
  dziecko_do_2_lat INTEGER CHECK (dziecko_do_2_lat IN (0,1)),
  pobiera_zasilek_bezrobotnych INTEGER CHECK (pobiera_zasilek_bezrobotnych IN (0,1)),
  dni_czesci_drugiego_rodzica INTEGER,
  nie_wykorzystano_rodzicielskiego INTEGER CHECK (nie_wykorzystano_rodzicielskiego IN (0,1)),
  wyrownanie_do_100 INTEGER CHECK (wyrownanie_do_100 IN (0,1)),
  wyrownanie_macierzynskiego_gr INTEGER,
  wyrownanie_miesiac_naleznosci TEXT,
  obliczenie_id INTEGER REFERENCES obliczenie_zapisane (id),       -- NULL: przerwa, ZUS albo przeniesione
  cofa_id INTEGER UNIQUE REFERENCES zasilek_nieobecnosc (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ("do" >= od),
  CHECK (przeniesione = 1 OR substr(od, 1, 7) = substr("do", 1, 7)),
  CHECK (przeniesione = 1 OR (kod IN ('111','121','122','131','151','152')) = (wyplaca IS NULL)),
  CHECK (przeniesione = 1 OR wyplaca IS 'platnik' OR (dni IS NULL AND kwota_gr IS NULL AND data_wyplaty IS NULL)),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

-- Wniosek o wyrównanie macierzyńskiego do 100 procent. Klasa DECYZJA, czynny jeden na umowę i datę porodu.
CREATE TABLE wniosek_wyrownania_macierzynskiego (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  data_porodu TEXT NOT NULL CHECK (date(data_porodu) IS data_porodu),
  zlozono TEXT CHECK (date(zlozono) IS zlozono),                    -- NULL: przeniesiony
  miesiac_naleznosci TEXT NOT NULL CHECK (date(miesiac_naleznosci || '-01') IS miesiac_naleznosci || '-01'),
  zasilek_nieobecnosc_id INTEGER REFERENCES zasilek_nieobecnosc (id),  -- wiersz 315 za ten miesiąc
  cofa_id INTEGER UNIQUE REFERENCES wniosek_wyrownania_macierzynskiego (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

CREATE TRIGGER trg_zasilek_nieobecnosc_dopinane_data_wyplaty BEFORE UPDATE OF data_wyplaty ON zasilek_nieobecnosc
WHEN OLD.data_wyplaty IS NOT NULL AND NEW.data_wyplaty IS NOT OLD.data_wyplaty
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Wartość wpisana raz nie zmienia się.'); END;
CREATE TRIGGER trg_zasilek_nieobecnosc_zmiana BEFORE UPDATE ON zasilek_nieobecnosc
WHEN NEW.id IS NOT OLD.id OR NEW.umowa_placowa_id IS NOT OLD.umowa_placowa_id OR NEW.miesiac_naleznosci IS NOT OLD.miesiac_naleznosci OR NEW.kod IS NOT OLD.kod OR NEW.od IS NOT OLD.od OR NEW."do" IS NOT OLD."do" OR NEW.wyplaca IS NOT OLD.wyplaca OR NEW.dni IS NOT OLD.dni OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.w_tym_podwyzszenie_gr IS NOT OLD.w_tym_podwyzszenie_gr OR NEW.podstawa_wymiaru IS NOT OLD.podstawa_wymiaru OR NEW.lista_plac_id IS NOT OLD.lista_plac_id OR NEW.rodzaj_opieki IS NOT OLD.rodzaj_opieki OR NEW.przyczyna IS NOT OLD.przyczyna OR NEW.drugi_rodzic IS NOT OLD.drugi_rodzic OR NEW.wniosek_30a_data IS NOT OLD.wniosek_30a_data OR NEW.data_porodu IS NOT OLD.data_porodu OR NEW.urodzenie_dziecka IS NOT OLD.urodzenie_dziecka OR NEW.inni_moga_zapewnic_opieke IS NOT OLD.inni_moga_zapewnic_opieke OR NEW.wymiar_pracy IS NOT OLD.wymiar_pracy OR NEW.zasilek_bezrobotnej_gr IS NOT OLD.zasilek_bezrobotnej_gr OR NEW.rodzicielski_w_pierwszym_roku IS NOT OLD.rodzicielski_w_pierwszym_roku OR NEW.przeniesione IS NOT OLD.przeniesione OR NEW.pobiera_wynagrodzenie IS NOT OLD.pobiera_wynagrodzenie OR NEW.wariant_wniosku IS NOT OLD.wariant_wniosku OR NEW.dziecko_do_2_lat IS NOT OLD.dziecko_do_2_lat OR NEW.pobiera_zasilek_bezrobotnych IS NOT OLD.pobiera_zasilek_bezrobotnych OR NEW.dni_czesci_drugiego_rodzica IS NOT OLD.dni_czesci_drugiego_rodzica OR NEW.nie_wykorzystano_rodzicielskiego IS NOT OLD.nie_wykorzystano_rodzicielskiego OR NEW.wyrownanie_do_100 IS NOT OLD.wyrownanie_do_100 OR NEW.wyrownanie_macierzynskiego_gr IS NOT OLD.wyrownanie_macierzynskiego_gr OR NEW.wyrownanie_miesiac_naleznosci IS NOT OLD.wyrownanie_miesiac_naleznosci OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zasilek_nieobecnosc_usun BEFORE DELETE ON zasilek_nieobecnosc
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zasilek_nieobecnosc_podmiana_wstaw BEFORE INSERT ON zasilek_nieobecnosc
WHEN EXISTS (SELECT 1 FROM zasilek_nieobecnosc p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zasilek_nieobecnosc_podmiana_zmiana BEFORE UPDATE ON zasilek_nieobecnosc
WHEN EXISTS (SELECT 1 FROM zasilek_nieobecnosc p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zasilek_nieobecnosc_cofa BEFORE INSERT ON zasilek_nieobecnosc
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zasilek_nieobecnosc o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_zmiana BEFORE UPDATE ON wniosek_wyrownania_macierzynskiego
WHEN NEW.id IS NOT OLD.id OR NEW.umowa_placowa_id IS NOT OLD.umowa_placowa_id OR NEW.data_porodu IS NOT OLD.data_porodu OR NEW.zlozono IS NOT OLD.zlozono OR NEW.miesiac_naleznosci IS NOT OLD.miesiac_naleznosci OR NEW.zasilek_nieobecnosc_id IS NOT OLD.zasilek_nieobecnosc_id OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_usun BEFORE DELETE ON wniosek_wyrownania_macierzynskiego
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_podmiana_wstaw BEFORE INSERT ON wniosek_wyrownania_macierzynskiego
WHEN EXISTS (SELECT 1 FROM wniosek_wyrownania_macierzynskiego p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_podmiana_zmiana BEFORE UPDATE ON wniosek_wyrownania_macierzynskiego
WHEN EXISTS (SELECT 1 FROM wniosek_wyrownania_macierzynskiego p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_cofa BEFORE INSERT ON wniosek_wyrownania_macierzynskiego
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM wniosek_wyrownania_macierzynskiego o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
CREATE TRIGGER trg_wniosek_wyrownania_macierzynskiego_czynny BEFORE INSERT ON wniosek_wyrownania_macierzynskiego
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM wniosek_wyrownania_macierzynskiego s WHERE s.umowa_placowa_id IS NEW.umowa_placowa_id AND s.data_porodu IS NEW.data_porodu AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM wniosek_wyrownania_macierzynskiego c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
