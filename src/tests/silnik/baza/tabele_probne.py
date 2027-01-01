"""Tabele próbne do testów wzorców. Dane są fikcyjne.

Każdy wzorzec z kontraktu ma tu swoją tabelę, a dokument ma trzy poziomy.
Klucze do tabel spoza próbnych (dekret, osoba) są zwykłymi liczbami, bo te tabele
nie istnieją w tym schemacie.
"""

from __future__ import annotations

from eliczydlo.silnik.baza.klasy import Klasa, Klucz, OpisTabeli, Pozycje

DDL = """
CREATE TABLE probny_zapis (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  lp INTEGER,
  data_ujecia TEXT NOT NULL CHECK (date(data_ujecia) IS data_ujecia),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES probny_zapis (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  UNIQUE (rok, lp),
  CHECK (zatwierdzono IS NULL OR lp IS NOT NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_probny_zapis_storno ON probny_zapis (koryguje_id)
  WHERE rodzaj_zapisu = 'storno';
CREATE TABLE probny_zapis_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zapis_id INTEGER NOT NULL REFERENCES probny_zapis (id),
  kolumna TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (zapis_id, kolumna)
) STRICT;

CREATE TABLE probny_przychod (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_uzyskania TEXT NOT NULL CHECK (date(data_uzyskania) IS data_uzyskania),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  kwota_gr INTEGER NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno')),
  koryguje_id INTEGER REFERENCES probny_przychod (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_probny_przychod_storno ON probny_przychod (koryguje_id)
  WHERE rodzaj_zapisu = 'storno';

CREATE TABLE zamkniecie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ksiega TEXT NOT NULL,
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT NOT NULL CHECK (date("do") IS "do" AND "do" >= od),
  cofa_id INTEGER UNIQUE REFERENCES zamkniecie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;

CREATE TABLE probny_decyzja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pozycja TEXT NOT NULL,
  rodzaj TEXT NOT NULL,
  okres TEXT NOT NULL CHECK (date(okres || '-01') IS okres || '-01'),
  osoba_id INTEGER,
  cofa_id INTEGER UNIQUE REFERENCES probny_decyzja (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;
CREATE TABLE probny_decyzja_punkt (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  decyzja_id INTEGER NOT NULL REFERENCES probny_decyzja (id),
  lp INTEGER NOT NULL,
  opis TEXT NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (decyzja_id, lp)
) STRICT;

CREATE TABLE probny_okno (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT,
  od TEXT NOT NULL CHECK (date(od) IS od),
  "do" TEXT CHECK ("do" IS NULL OR ("do" >= od AND date("do") IS "do")),
  utworzono TEXT NOT NULL
) STRICT;

CREATE TABLE probny_dziennik (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opis TEXT NOT NULL,
  dekret_id INTEGER,
  utworzono TEXT NOT NULL
) STRICT;

CREATE TABLE probny_dokument (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numer TEXT NOT NULL CHECK (trim(numer) <> ''),
  data_wystawienia TEXT NOT NULL CHECK (date(data_wystawienia) IS data_wystawienia),
  korekta TEXT NOT NULL CHECK (korekta IN ('calosc','roznica')),
  koryguje_id INTEGER REFERENCES probny_dokument (id),
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL
) STRICT;
CREATE TABLE probny_dokument_pozycja (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dokument_id INTEGER NOT NULL REFERENCES probny_dokument (id),
  lp INTEGER NOT NULL,
  opis TEXT NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (dokument_id, lp)
) STRICT;
CREATE TABLE probny_dokument_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dokument_id INTEGER NOT NULL REFERENCES probny_dokument (id),
  pozycja_id INTEGER NOT NULL REFERENCES probny_dokument_pozycja (id),
  kolumna TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (pozycja_id, kolumna)
) STRICT;
"""

OPISY: dict[str, OpisTabeli] = {
    # Wzorzec 1: zapis z pozycjami.
    "probny_zapis": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="rdzen",
        pozycje=(Pozycje(tabela="probny_zapis_kwota", klucz="zapis_id", grupa_storna=("kolumna",)),),
        klucze=(Klucz(("rok", "lp")),),
    ),
    # Wzorzec 2: zapis bez pozycji, z zamknięciem księgi.
    "probny_przychod": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="rdzen",
        ksiegi=("ryczalt",),
        data_okresu="data_uzyskania",
    ),
    # Wzorzec 3: decyzja z pozycjami i kluczem czynnym.
    "probny_decyzja": OpisTabeli(
        klasa=Klasa.DECYZJA,
        tworzy="rdzen",
        pozycje=(Pozycje(tabela="probny_decyzja_punkt", klucz="decyzja_id"),),
        klucz_czynny=("pozycja", "rodzaj", "okres", "osoba_id"),
    ),
    # Wzorzec 4: okno z kluczem.
    "probny_okno": OpisTabeli(
        klasa=Klasa.OKNO,
        tworzy="rdzen",
        klucz_okna=("rodzaj",),
    ),
    # Dziennik z kolumną, którą wolno wpisać raz.
    "probny_dziennik": OpisTabeli(
        klasa=Klasa.DZIENNIK,
        tworzy="rdzen",
        dopinane=("dekret_id",),
    ),
    # Dokument o trzech poziomach: nagłówek, pozycja i kwota z kluczem do nagłówka.
    "probny_dokument": OpisTabeli(
        klasa=Klasa.DOKUMENT,
        tworzy="rdzen",
        pozycje=(
            Pozycje(tabela="probny_dokument_pozycja", klucz="dokument_id"),
            Pozycje(tabela="probny_dokument_kwota", klucz="dokument_id"),
        ),
        korekta="calosc",
    ),
    # Zamknięcie księgi, które cofa się przez `cofa_id`.
    "zamkniecie": OpisTabeli(
        klasa=Klasa.DECYZJA,
        tworzy="rdzen",
    ),
}
