-- Podatek u źródła od wypłat spółki. Storno to wiersz z `koryguje_id`, a wypłata zostaje. Kwoty w groszach.
-- Storno ma ujemne kwoty, bo `zapis.stornuj` odwraca znak każdej kwoty, więc kwoty dodatnie wymusza tylko wiersz pierwotny.
CREATE TABLE cit_wyplata_zrodlo (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kontrahent_id INTEGER NOT NULL REFERENCES kontrahent (id),
  tytul TEXT NOT NULL CHECK (tytul IN ('odsetki_i_licencje','widowiska_i_sport','uslugi_niematerialne','dywidenda','zyski_kapitalowe_raj')),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  kwota_gr INTEGER NOT NULL,
  podstawa_gr INTEGER NOT NULL,
  waluta TEXT NOT NULL CHECK (length(waluta) = 3),
  kwota_wal TEXT NOT NULL,
  kurs TEXT NOT NULL,
  w_tym_nadwyzka_gr INTEGER NOT NULL,
  podatek_gr INTEGER NOT NULL,
  preferencja TEXT NOT NULL CHECK (preferencja IN ('brak','umowa','zwolnienie')),
  stawka_umowna TEXT,
  obliczenie_id INTEGER NOT NULL REFERENCES obliczenie_zapisane (id),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno')),
  koryguje_id INTEGER REFERENCES cit_wyplata_zrodlo (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL)),
  CHECK (rodzaj_zapisu = 'storno' OR (kwota_gr > 0 AND podstawa_gr >= 0 AND podatek_gr >= 0 AND w_tym_nadwyzka_gr >= 0))
) STRICT;
CREATE UNIQUE INDEX uq_cit_wyplata_zrodlo_storno ON cit_wyplata_zrodlo (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Kartoteka certyfikatów rezydencji: jeden wpis na certyfikat, odbiorca albo kontrahent, nie obaj naraz.
-- Certyfikat bez `certyfikat_do` nie ma okresu ważności; reguła liczy wtedy 12 miesięcy od `certyfikat_od`.
CREATE TABLE rezydencja_odbiorcy (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kontrahent_id INTEGER REFERENCES kontrahent (id),
  osoba_id INTEGER REFERENCES osoba (id),
  kraj TEXT NOT NULL CHECK (length(kraj) = 2 AND kraj = upper(kraj)),
  certyfikat_od TEXT CHECK (certyfikat_od IS NULL OR date(certyfikat_od) IS certyfikat_od),
  certyfikat_do TEXT CHECK (certyfikat_do IS NULL OR date(certyfikat_do) IS certyfikat_do),
  zmiana_siedziby_od TEXT CHECK (zmiana_siedziby_od IS NULL OR date(zmiana_siedziby_od) IS zmiana_siedziby_od),
  utworzono TEXT NOT NULL,
  CHECK ((kontrahent_id IS NULL) <> (osoba_id IS NULL)),
  CHECK (certyfikat_do IS NULL OR certyfikat_od IS NULL OR certyfikat_do >= certyfikat_od)
) STRICT;

-- Wyzwalacze z wzorce.wyzwalacze dla opisu w klasy.TABELE; kontrola schematu porownuje je z tekstem generatora.
CREATE TRIGGER trg_cit_wyplata_zrodlo_zmiana BEFORE UPDATE ON cit_wyplata_zrodlo
WHEN NEW.id IS NOT OLD.id OR NEW.kontrahent_id IS NOT OLD.kontrahent_id OR NEW.tytul IS NOT OLD.tytul OR NEW.dzien IS NOT OLD.dzien OR NEW.kwota_gr IS NOT OLD.kwota_gr OR NEW.podstawa_gr IS NOT OLD.podstawa_gr OR NEW.waluta IS NOT OLD.waluta OR NEW.kwota_wal IS NOT OLD.kwota_wal OR NEW.kurs IS NOT OLD.kurs OR NEW.w_tym_nadwyzka_gr IS NOT OLD.w_tym_nadwyzka_gr OR NEW.podatek_gr IS NOT OLD.podatek_gr OR NEW.preferencja IS NOT OLD.preferencja OR NEW.stawka_umowna IS NOT OLD.stawka_umowna OR NEW.obliczenie_id IS NOT OLD.obliczenie_id OR NEW.rodzaj_zapisu IS NOT OLD.rodzaj_zapisu OR NEW.koryguje_id IS NOT OLD.koryguje_id OR NEW.powod_korekty IS NOT OLD.powod_korekty OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_wyplata_zrodlo_usun BEFORE DELETE ON cit_wyplata_zrodlo
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_cit_wyplata_zrodlo_storno BEFORE INSERT ON cit_wyplata_zrodlo
WHEN NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM cit_wyplata_zrodlo o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND NEW.kwota_gr IS -o.kwota_gr AND NEW.podstawa_gr IS -o.podstawa_gr AND NEW.podatek_gr IS -o.podatek_gr)
BEGIN SELECT RAISE(ABORT, 'baza.storno_niezgodne|Storno nie znosi zapisu do zera.'); END;
CREATE TRIGGER trg_cit_wyplata_zrodlo_podmiana_wstaw BEFORE INSERT ON cit_wyplata_zrodlo
WHEN EXISTS (SELECT 1 FROM cit_wyplata_zrodlo p WHERE (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_cit_wyplata_zrodlo_podmiana_zmiana BEFORE UPDATE ON cit_wyplata_zrodlo
WHEN EXISTS (SELECT 1 FROM cit_wyplata_zrodlo p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.koryguje_id = NEW.koryguje_id AND p.rodzaj_zapisu = 'storno' AND NEW.rodzaj_zapisu = 'storno')))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_rezydencja_odbiorcy_usun BEFORE DELETE ON rezydencja_odbiorcy
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
