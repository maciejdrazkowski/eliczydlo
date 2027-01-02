-- Ulga na złe długi CIT, art. 18f ustawy o CIT. Wiersz odpowiedzi zapisuje operacja, pozostałe cztery etapy zapisuje zatwierdzenie roku.
-- Cofnięcie to osobny wiersz z `cofa_id`, a wiersz cofany zostaje. Odpowiedzi i kwoty z ujęć nie zmieniają się po zapisie.
-- Brak wartości w kolumnach odpowiedzi to NULL: program nie przyjmuje „nie” w miejscu, gdzie nikt nie odpowiedział.
CREATE TABLE cit_zly_dlug (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rozrachunek_id INTEGER NOT NULL REFERENCES rozrachunek (id),
  strona TEXT NOT NULL CHECK (strona IN ('wierzyciel', 'dluznik')),
  etap TEXT NOT NULL CHECK (etap IN ('odpowiedz', 'dzien_90', 'rozliczenie', 'reszta')),
  okres_od TEXT NOT NULL CHECK (date(okres_od) IS okres_od),
  okres_do TEXT NOT NULL CHECK (date(okres_do) IS okres_do),
  zrodlo TEXT NOT NULL CHECK (zrodlo IN ('inne', 'kapitalowe')),
  -- Rok, w którym powstała kwota: dzień 90. albo rok, z którego pochodzi reszta lub powrót. NULL tylko przy odpowiedzi.
  rok_powstania INTEGER CHECK (rok_powstania IS NULL OR rok_powstania BETWEEN 1900 AND 9999),
  -- Kwota ujęta albo reszta w groszach. NULL tylko przy odpowiedzi.
  kwota_gr INTEGER,
  -- Część kwoty użyta w roku. NULL, gdy wiersz nie odlicza ani nie zwiększa.
  uzyto_gr INTEGER CHECK (uzyto_gr IS NULL OR uzyto_gr >= 0),
  -- Nieuregulowana podstawa korekty w groszach na koniec okresu wiersza.
  podstawa_korekty_gr INTEGER,
  postepowanie INTEGER CHECK (postepowanie IS NULL OR postepowanie IN (0, 1)),
  opodatkowana_w_polsce INTEGER CHECK (opodatkowana_w_polsce IS NULL OR opodatkowana_w_polsce IN (0, 1)),
  w_kosztach_inaczej INTEGER CHECK (w_kosztach_inaczej IS NULL OR w_kosztach_inaczej IN (0, 1)),
  wybrana INTEGER CHECK (wybrana IS NULL OR wybrana IN (0, 1)),
  data_dokumentu TEXT CHECK (data_dokumentu IS NULL OR date(data_dokumentu) IS data_dokumentu),
  kwota_ujeta_gr INTEGER,
  cofa_id INTEGER UNIQUE REFERENCES cit_zly_dlug (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)),
  CHECK ((etap = 'odpowiedz') = (kwota_gr IS NULL)),
  CHECK (uzyto_gr IS NULL OR kwota_gr IS NULL OR uzyto_gr <= kwota_gr)) STRICT;

CREATE TRIGGER trg_cit_zly_dlug_zmiana BEFORE UPDATE ON cit_zly_dlug
WHEN NEW.id IS NOT OLD.id OR NEW.rozrachunek_id IS NOT OLD.rozrachunek_id OR NEW.strona IS NOT OLD.strona
  OR NEW.etap IS NOT OLD.etap OR NEW.okres_od IS NOT OLD.okres_od OR NEW.okres_do IS NOT OLD.okres_do
  OR NEW.zrodlo IS NOT OLD.zrodlo OR NEW.rok_powstania IS NOT OLD.rok_powstania OR NEW.kwota_gr IS NOT OLD.kwota_gr
  OR NEW.uzyto_gr IS NOT OLD.uzyto_gr OR NEW.podstawa_korekty_gr IS NOT OLD.podstawa_korekty_gr
  OR NEW.postepowanie IS NOT OLD.postepowanie OR NEW.opodatkowana_w_polsce IS NOT OLD.opodatkowana_w_polsce
  OR NEW.w_kosztach_inaczej IS NOT OLD.w_kosztach_inaczej OR NEW.wybrana IS NOT OLD.wybrana
  OR NEW.data_dokumentu IS NOT OLD.data_dokumentu OR NEW.kwota_ujeta_gr IS NOT OLD.kwota_ujeta_gr
  OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;

CREATE TRIGGER trg_cit_zly_dlug_usun BEFORE DELETE ON cit_zly_dlug
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;

CREATE TRIGGER trg_cit_zly_dlug_cofa BEFORE INSERT ON cit_zly_dlug
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM cit_zly_dlug o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;

-- Jeden czynny wiersz o tym samym kluczu: rozrachunek, etap, początek okresu i rok powstania (NULL równa się NULL).
CREATE TRIGGER trg_cit_zly_dlug_czynny BEFORE INSERT ON cit_zly_dlug
WHEN NEW.cofa_id IS NULL AND EXISTS (
    SELECT 1 FROM cit_zly_dlug s WHERE s.rozrachunek_id IS NEW.rozrachunek_id AND s.etap IS NEW.etap
    AND s.okres_od IS NEW.okres_od AND s.rok_powstania IS NEW.rok_powstania AND s.cofa_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM cit_zly_dlug c WHERE c.cofa_id = s.id))
BEGIN SELECT RAISE(ABORT, 'baza.jest_czynny|Taki wpis już jest. Najpierw go cofnij.'); END;
