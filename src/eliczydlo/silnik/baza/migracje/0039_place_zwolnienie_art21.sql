-- Zwolnienia z art. 21 PIT dla umowy płacowej: rezygnacja z pkt 148 i oświadczenia o pkt 152 do 154.
-- Kolumna wskazuje pierwsze okno umowy (`umowa_nr`), więc zwolnienie przeżywa aneksy tej samej umowy.
-- Wiersz nie usuwa się; wycofanie wpisuje datę w `wycofano`.
CREATE TABLE umowa_zwolnienie_art21 (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  umowa_placowa_id INTEGER NOT NULL REFERENCES umowa_placowa (id),
  punkt TEXT NOT NULL CHECK (punkt IN ('mlodzi_148','powrot_152','rodzina_153','senior_154')),
  stosuj INTEGER NOT NULL CHECK (stosuj IN (0,1)),         -- 0 = rezygnacja z pkt 148, 1 = oświadczenie o stosowaniu pkt 152 do 154
  rok_od INTEGER CHECK (rok_od BETWEEN 2022 AND 2100),     -- pierwszy rok zwolnienia z oświadczenia; NULL = punkt bez roku
  rok_do INTEGER CHECK (rok_do BETWEEN 2022 AND 2100),     -- ostatni rok zwolnienia z oświadczenia; NULL = punkt bez roku
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),  -- NULL = do odwołania
  data_oswiadczenia TEXT NOT NULL CHECK (date(data_oswiadczenia) IS data_oswiadczenia),
  wycofano TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((punkt = 'mlodzi_148') = (stosuj = 0)),
  CHECK ((punkt = 'powrot_152') = (rok_od IS NOT NULL)),
  CHECK ((rok_od IS NULL) = (rok_do IS NULL)),
  CHECK (rok_do IS NULL OR rok_do >= rok_od)
) STRICT;

CREATE TRIGGER trg_umowa_zwolnienie_art21_usun BEFORE DELETE ON umowa_zwolnienie_art21
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
