-- Polityka rachunkowości: wersje z datą obowiązywania. Zmiana domyka poprzednią wersję dniem przed nową,
-- więc zamknięte lata nadal liczą się regułami, które obowiązywały wtedy. Wiersz nie ma wartości domyślnych:
-- brak wpisu to odmowa, a nie typowy zestaw uproszczeń.
CREATE TABLE polityka_rachunkowosci (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK ("do" IS NULL OR (date("do") IS "do" AND "do" >= od)),
  uchwala_data TEXT NOT NULL CHECK (date(uchwala_data) IS uchwala_data),
  uchwala_oznaczenie TEXT NOT NULL CHECK (trim(uchwala_oznaczenie) <> ''),
  zalacznik_sprawozdania TEXT NOT NULL CHECK (zalacznik_sprawozdania IN ('ZAL_1','ZAL_4','ZAL_5')),
  wariant_rzis TEXT NOT NULL CHECK (wariant_rzis IN ('POROWNAWCZY','KALKULACYJNY')),
  odroczony_podatek INTEGER NOT NULL CHECK (odroczony_podatek IN (0,1)),
  amortyzacja_podatkowa INTEGER NOT NULL CHECK (amortyzacja_podatkowa IN (0,1)),
  prog_rmk_gr INTEGER NOT NULL CHECK (prog_rmk_gr >= 0),
  leasing_podatkowy INTEGER NOT NULL CHECK (leasing_podatkowy IN (0,1)),
  rachunek_przeplywow INTEGER NOT NULL CHECK (rachunek_przeplywow IN (0,1)),
  bez_sprawozdania_z_dzialalnosci INTEGER NOT NULL CHECK (bez_sprawozdania_z_dzialalnosci IN (0,1)),
  konto_emerytalne TEXT CHECK (konto_emerytalne IS NULL OR trim(konto_emerytalne) <> ''),
  metoda_wyceny TEXT CHECK (metoda_wyceny IS NULL OR trim(metoda_wyceny) <> ''),
  metoda_zapasow TEXT CHECK (metoda_zapasow IS NULL OR metoda_zapasow IN ('ILOSCIOWO_WARTOSCIOWA','ILOSCIOWA','WARTOSCIOWA','ODPIS_W_KOSZTY')),
  rezygnacja_z_ostroznosci INTEGER NOT NULL CHECK (rezygnacja_z_ostroznosci IN (0,1)),
  eksploatacja_od TEXT CHECK (eksploatacja_od IS NULL OR date(eksploatacja_od) IS eksploatacja_od),
  ochrona_danych TEXT CHECK (ochrona_danych IS NULL OR trim(ochrona_danych) <> ''),
  utworzono TEXT NOT NULL) STRICT;
CREATE TRIGGER trg_polityka_rachunkowosci_usun BEFORE DELETE ON polityka_rachunkowosci
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_polityka_rachunkowosci_zamkniety BEFORE INSERT ON polityka_rachunkowosci
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('handlowe') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_polityka_rachunkowosci_okno_wstaw BEFORE INSERT ON polityka_rachunkowosci
WHEN EXISTS (SELECT 1 FROM polityka_rachunkowosci p WHERE NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_polityka_rachunkowosci_okno_zmiana BEFORE UPDATE ON polityka_rachunkowosci
WHEN EXISTS (SELECT 1 FROM polityka_rachunkowosci p WHERE p.id <> NEW.id AND NEW.od <= COALESCE(p."do", '9999-12-31') AND COALESCE(NEW."do", '9999-12-31') >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
