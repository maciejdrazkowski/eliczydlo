-- Przypisanie konta do pozycji sprawozdania. Czynny wiersz jest jeden na parę układu i strony, a poprzedni zostaje wycofany.
-- Baza pilnuje wartości, jednego czynnego wiersza i braku usuwania. Źródło przypisania i odmowy liczy usługa.
CREATE TABLE konto_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  konto_id INTEGER NOT NULL REFERENCES konto (id),
  uklad TEXT NOT NULL CHECK (uklad IN ('BILANS','RZIS_POR','RZIS_KALK')),
  strona TEXT NOT NULL CHECK (strona IN ('WN','MA','OBIE')),
  pozycja TEXT NOT NULL,
  pozycja_po_12 TEXT,
  powiazana INTEGER NOT NULL CHECK (powiazana IN (0,1)),
  wycofano TEXT,
  utworzono TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX uq_konto_pozycja ON konto_pozycja (konto_id, uklad, strona) WHERE wycofano IS NULL;
CREATE TRIGGER trg_konto_pozycja_usun BEFORE DELETE ON konto_pozycja
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
