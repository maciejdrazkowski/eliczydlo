-- Rok obrotowy. Granice liczy reguła modułu ksiąg. Baza pilnuje tego, czego reguła nie widzi w jednym wierszu:
-- poprawnych dat, rodzajów, nazw, braku nakładania się lat i zamknięcia ksiąg.
CREATE TABLE okres_obrotowy (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nazwa TEXT NOT NULL UNIQUE CHECK (trim(nazwa) <> ''),
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  rodzaj TEXT CHECK (rodzaj IN ('ZWYKLY','PIERWSZY','PIERWSZY_POLACZONY','PO_ZMIANIE','KONIEC_KSIAG')),
  przyjety_od TEXT CHECK (przyjety_od IS NULL OR date(przyjety_od) IS przyjety_od),
  podstawa_zamkniecia TEXT CHECK (podstawa_zamkniecia IN ('ZAKONCZENIE_DZIALALNOSCI','PRZEKSZTALCENIE',
    'PRZEJECIE_JEDNOSTKI','PODZIAL_LUB_POLACZENIE','OGLOSZENIE_UPADLOSCI','OTWARCIE_LIKWIDACJI')),
  utworzono TEXT NOT NULL) STRICT;
CREATE TRIGGER trg_okres_obrotowy_zamkniety BEFORE INSERT ON okres_obrotowy
WHEN EXISTS (SELECT 1 FROM zamkniecie z WHERE z.ksiega IN ('handlowe') AND z.cofa_id IS NULL
    AND NEW.od BETWEEN z.od AND z."do"
    AND NOT EXISTS (SELECT 1 FROM zamkniecie c WHERE c.cofa_id = z.id))
BEGIN SELECT RAISE(ABORT, 'baza.okres_zamkniety|Okres jest zamknięty.'); END;
CREATE TRIGGER trg_okres_obrotowy_nakladanie_wstaw BEFORE INSERT ON okres_obrotowy
WHEN EXISTS (SELECT 1 FROM okres_obrotowy p WHERE NEW.od <= p."do" AND NEW."do" >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
CREATE TRIGGER trg_okres_obrotowy_nakladanie_zmiana BEFORE UPDATE ON okres_obrotowy
WHEN EXISTS (SELECT 1 FROM okres_obrotowy p WHERE p.id <> NEW.id AND NEW.od <= p."do" AND NEW."do" >= p.od)
BEGIN SELECT RAISE(ABORT, 'baza.okno_naklada_sie|Okno nachodzi na inne okno tego klucza.'); END;
