-- Umowy płacowe: każde okno to warunki umowy od dnia do dnia. Okna jednej umowy dzielą wspólny `umowa_nr`,
-- czyli id pierwszego okna, więc klucz obcy z list płac i zwolnień wskazuje cały stosunek prawny.
CREATE TABLE umowa_placowa (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  umowa_nr INTEGER NOT NULL,                         -- id pierwszego okna tej umowy; wspólny dla jej wszystkich okien
  osoba_id INTEGER NOT NULL REFERENCES osoba (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('umowa_o_prace','umowa_zlecenia','powolanie','umowa_o_dzielo')),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),          -- NULL = trwa
  wynagradzany INTEGER NOT NULL CHECK (wynagradzany IN (0,1)),
  kup TEXT NOT NULL CHECK (kup IN ('podstawowe','podwyzszone','procent20','tworca','brak')),
  pit2 INTEGER NOT NULL CHECK (pit2 IN (0,1)),
  pit2_platnikow INTEGER CHECK (pit2_platnikow IN (1,2,3)),                        -- NULL = nie ma PIT-2
  wniosek_31c INTEGER NOT NULL CHECK (wniosek_31c IN (0,1)),
  oswiadczenie_innego_tytulu TEXT CHECK (oswiadczenie_innego_tytulu IN ('student_do_26','zbieg_z_etatem')), -- NULL = brak
  oswiadczenie_data TEXT CHECK (oswiadczenie_data IS NULL OR date(oswiadczenie_data) IS oswiadczenie_data),  -- NULL = brak oświadczenia
  zarzad_inny_platnik INTEGER CHECK (zarzad_inny_platnik IN (0,1)),                -- NULL = nie dotyczy albo brak odpowiedzi
  wymiar_licznik INTEGER CHECK (wymiar_licznik > 0),                               -- NULL = umowa bez wymiaru
  wymiar_mianownik INTEGER CHECK (wymiar_mianownik > 0),                           -- NULL = umowa bez wymiaru
  norma_dobowa TEXT,                                                               -- godziny; NULL = nie podano
  dzielo_na_rzecz_pracodawcy INTEGER CHECK (dzielo_na_rzecz_pracodawcy IN (0,1)),  -- NULL = nie dotyczy albo brak odpowiedzi
  zwolnienie_fp TEXT CHECK (zwolnienie_fp IN ('powrot_z_urlopu','bezrobotny_50','bezrobotny_do_30')),        -- NULL = brak
  zwolnienie_fp_data TEXT CHECK (zwolnienie_fp_data IS NULL OR date(zwolnienie_fp_data) IS zwolnienie_fp_data), -- NULL = brak
  naleznosc_umowy_gr INTEGER CHECK (naleznosc_umowy_gr > 0),                       -- NULL = nie podano
  naleznosc_nieokreslona INTEGER NOT NULL CHECK (naleznosc_nieokreslona IN (0,1)),
  dzialalnosc_oswiadczenie_data TEXT CHECK (dzialalnosc_oswiadczenie_data IS NULL
    OR date(dzialalnosc_oswiadczenie_data) IS dzialalnosc_oswiadczenie_data),      -- NULL = brak oświadczenia z art. 41 ust. 2
  utworzono TEXT NOT NULL,
  CHECK ((oswiadczenie_innego_tytulu IS NULL) = (oswiadczenie_data IS NULL)),
  CHECK (oswiadczenie_innego_tytulu IS NULL OR rodzaj = 'umowa_zlecenia'),
  CHECK ((wymiar_licznik IS NULL) = (wymiar_mianownik IS NULL)),
  CHECK (wymiar_licznik IS NULL OR (rodzaj = 'umowa_o_prace' AND wymiar_licznik <= wymiar_mianownik)),
  CHECK (norma_dobowa IS NULL OR rodzaj = 'umowa_o_prace'),
  CHECK (rodzaj = 'powolanie' OR wynagradzany = 1),
  CHECK (zarzad_inny_platnik IS NULL OR rodzaj = 'powolanie'),
  CHECK (dzielo_na_rzecz_pracodawcy IS NULL OR rodzaj = 'umowa_o_dzielo'),
  CHECK (rodzaj <> 'umowa_o_dzielo' OR kup IN ('procent20','tworca')),
  CHECK ((zwolnienie_fp IS NULL) = (zwolnienie_fp_data IS NULL)),
  CHECK (zwolnienie_fp IS NULL OR rodzaj = 'umowa_o_prace'),
  CHECK (dzialalnosc_oswiadczenie_data IS NULL OR rodzaj IN ('umowa_zlecenia','umowa_o_dzielo')),
  CHECK ((pit2 = 1) = (pit2_platnikow IS NOT NULL))) STRICT;
CREATE INDEX ix_umowa_placowa_osoba ON umowa_placowa (osoba_id, od);
-- Nowe okno tej samej umowy musi wskazywać pierwsze okno tej osoby i rodzaju. Pierwsze okno ma id = umowa_nr.
CREATE TRIGGER trg_umowa_placowa_nr BEFORE INSERT ON umowa_placowa
WHEN NEW.umowa_nr IS NOT NEW.id AND NOT EXISTS (
  SELECT 1 FROM umowa_placowa p WHERE p.id = NEW.umowa_nr AND p.umowa_nr = p.id
    AND p.osoba_id = NEW.osoba_id AND p.rodzaj = NEW.rodzaj)
BEGIN SELECT RAISE(ABORT, 'baza.umowa_nr|Nowe warunki muszą należeć do istniejącej umowy tej osoby.'); END;
CREATE TRIGGER trg_umowa_placowa_usun BEFORE DELETE ON umowa_placowa
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
-- Okna jednej umowy nie mogą się nakładać, a różne umowy tej samej osoby mogą.
CREATE TRIGGER trg_umowa_placowa_okno_wstaw BEFORE INSERT ON umowa_placowa
WHEN EXISTS (SELECT 1 FROM umowa_placowa p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.umowa_nr IS NEW.umowa_nr)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_umowa_placowa_okno_zmiana BEFORE UPDATE ON umowa_placowa
WHEN EXISTS (SELECT 1 FROM umowa_placowa p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od AND p.umowa_nr IS NEW.umowa_nr)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
-- Składki są przypięte do konkretnego okna, bo zakres może się zmienić razem z warunkami.
ALTER TABLE zakres_skladek ADD COLUMN umowa_placowa_id INTEGER REFERENCES umowa_placowa (id)
  CHECK ((okres_ubezpieczenia_id IS NULL) <> (umowa_placowa_id IS NULL));
CREATE UNIQUE INDEX uq_zakres_skladek_umowa ON zakres_skladek (umowa_placowa_id, skladka)
  WHERE umowa_placowa_id IS NOT NULL AND wycofano IS NULL;
