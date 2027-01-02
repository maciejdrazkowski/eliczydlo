-- Spis inwentaryzacji: nagłówek z dniem ustalenia stanu i pozycje z kwotami w groszach.
-- Storno odwraca kwoty do zera, poprawka idzie przez `koryguje_id`. Zatwierdzony spis się nie zmienia.
CREATE TABLE inwentaryzacja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  okres_obrotowy_id INTEGER NOT NULL REFERENCES okres_obrotowy (id),
  powod TEXT NOT NULL CHECK (powod IN ('koniec_roku','zakonczenie_dzialalnosci','likwidacja','upadlosc')),
  dzien TEXT NOT NULL CHECK (date(dzien) IS dzien),
  osoba TEXT NOT NULL CHECK (trim(osoba) <> ''),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES inwentaryzacja (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))) STRICT;
CREATE UNIQUE INDEX uq_inwentaryzacja_storno ON inwentaryzacja (koryguje_id) WHERE rodzaj_zapisu = 'storno';

-- Pozycja spisu: jeden składnik na konto. Stan księgowy to saldo całego konta, więc konto nie może się powtórzyć.
-- Wyjaśnienie bez wartości znaczy różnicę jeszcze niewyjaśnioną.
CREATE TABLE inwentaryzacja_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  inwentaryzacja_id INTEGER NOT NULL REFERENCES inwentaryzacja (id),
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('gotowka','papiery_materialne','zapasy','zapasy_strzezone',
    'srodki_trwale','srodki_trwale_strzezone','nieruchomosc','nieruchomosc_inwestycyjna','maszyny_w_budowie',
    'rachunek_bankowy','naleznosc','pozyczka_udzielona','powierzone_kontrahentom','grunt_lub_prawo',
    'srodek_trudno_dostepny','naleznosc_sporna','rozrachunek_z_osoba_bez_ksiag','publicznoprawne','pozostale')),
  metoda TEXT NOT NULL CHECK (metoda IN ('spis','potwierdzenie_salda','weryfikacja')),
  opis TEXT NOT NULL,
  konto TEXT NOT NULL,
  strona TEXT NOT NULL CHECK (strona IN ('WN','MA')),
  data_spisu TEXT NOT NULL CHECK (date(data_spisu) IS data_spisu),
  stan_stwierdzony_gr INTEGER NOT NULL,
  zwiekszenia_gr INTEGER NOT NULL,
  zmniejszenia_gr INTEGER NOT NULL,
  stan_ksiegowy_gr INTEGER NOT NULL,
  wyjasnienie TEXT,
  utworzono TEXT NOT NULL,
  UNIQUE (inwentaryzacja_id, konto)) STRICT;
