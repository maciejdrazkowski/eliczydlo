"""Plik KEDU 5.7 z jedną deklaracją ZUS DRA miesięczną.

Zakres: płatnik to ubezpieczony opłacający składki wyłącznie za siebie,
kod tytułu ubezpieczenia 05 10 (zbieg tytułów, README, sekcja „Co robi”),
czyli deklaracja ma tylko składkę zdrowotną, a składki społeczne są
zerowe. Inny kod tytułu zatrzymuje już warstwa usług (`podatki.ubezpieczenie
.wymagaj_zbiegu_tytulow`); sprawdzenie kodu w `buduj_xml` zostaje jako
obrona samego generatora.
Kwoty składki pochodzą wyłącznie z `podatki.deklaracja
.skladka_za_miesiac_wg_profilu` (składa je warstwa usług, `uslugi.zus`);
ten moduł niczego nie liczy poza sumami kontrolnymi formularza.

Źródła elementów i pól (niczego spoza nich):

* schemat `core/schematy_xsd/kedu_5_7.xsd` (namespace
  `http://www.zus.pl/2026/KEDU_5_7`);
* Załącznik nr 1 do specyfikacji EWD 2.27 („Zakres informacyjny dokumentu
  ZUS DRA”, ZUS BIP: Wymagania dla oprogramowania interfejsowego →
  Dokumenty ubezpieczeniowe) i specyfikacja EWD 2.27, rozdział 2.1
  (nagłówek KEDU: wypełnia się tylko element `program`);
* wzorcowy plik `DRA.xml` z danych testowych ZUS (ten sam pakiet) dla pól,
  które Załącznik 1 opisuje jako „Wprowadzić kwotę” bez reguły, kiedy je
  pomijać (blok IV p1–p37, V p1–p5);
* wydruk DRA 01 09/2026 z e-Płatnika 5.7 (test) dla bloków VII, VIII,
  X i XI.

Pola pomijane i dlaczego:

* nagłówek dokumentu, `identyfikacja.PL`, cechy, statusy, I.p3 i I.p4,
  VI.p6, stopka — Załącznik 1: „Nie wypełniać”;
* II.p4 i II.p5 (dokument tożsamości) — płatnik ma PESEL; wzorcowy
  `DRA.xml` ZUS też ich nie ma przy PESEL-u;
* II.p6 (nazwa skrócona) — program nie ma jej w konfiguracji, a pole jest
  opcjonalne; nie zgadujemy brzmienia z rejestru ZUS;
* III.p3 (stopa wypadkowa), X.p6 — puste na wydruku wzorcowym;
* XI poza formą obowiązującą w miesiącu, XII (roczne rozliczenie) — patrz
  `BrakWzoruKEDUError`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.core.xsd import WalidatorXSD

PLIK_XSD = "kedu_5_7.xsd"
PRZESTRZEN_NAZW = "http://www.zus.pl/2026/KEDU_5_7"
#: EWD 2.27, Tabela 1: „Dla bieżącej wersji KEDU przyjmuje stałą wartość 1”.
WERSJA_SCHEMATU = "1"
#: Termin przesyłania deklaracji (I.p1, pole słownikowe). Wartość z
#: wydruku wzorcowego e-Płatnika i z `DRA.xml` ZUS.
TERMIN_PRZESYLANIA = "6"
#: Jedyny tytuł, dla którego zerowe składki społeczne są prawdą: 05 10,
#: osoba prowadząca działalność, która z niej opłaca tylko zdrowotną.
KOD_UBEZPIECZENIA_ZDROWOTNE = "0510"

_ZERO = Decimal("0.00")
_GROSZ = Decimal("0.01")
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_PESEL_WAGI = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
#: Dziesiątki w polu miesiąca PESEL-u (mm // 20) -> stulecie urodzenia.
_PESEL_STULECIA = {0: 1900, 1: 2000, 2: 2100, 3: 2200, 4: 1800}


class DraKeduError(ValueError):
    """Deklaracji nie da się zbudować z tych danych — plik nie powstaje."""


class BrakWzoruKEDUError(DraKeduError):
    """Okres, dla którego DRA ma treść, której generator nie zna.

    DRA za kwiecień niesie roczne rozliczenie składki zdrowotnej (blok
    XII), a generator buduje tylko deklarację miesięczną bez XII."""


class DraNiezgodnaZSchematemError(DraKeduError):
    """Zbudowany XML nie przechodzi `kedu_5_7.xsd`."""


@dataclass(frozen=True)
class DaneDRA:
    """Wszystko, co wchodzi do deklaracji. `forma` to 'liniowy' albo
    'skala' (forma obowiązująca w miesiącu), `dochod_podstawy` to dochód
    miesiąca poprzedzającego (ujemny przy stracie; do bloku XI idzie wtedy
    0,00 — patrz `dochod_do_bloku_xi`), `podstawa` to podstawa wymiaru składki
    zdrowotnej (dochód, nie mniej niż podstawa minimalna), `skladka` to
    składka zdrowotna należna za `okres`."""

    okres: str
    nip: str
    regon: str | None
    pesel: str
    nazwisko: str
    imie: str
    data_urodzenia: date
    kod_tytulu: str
    forma: str
    dochod_podstawy: Decimal
    podstawa: Decimal
    skladka: Decimal
    data_wypelnienia: date
    producent: str
    symbol: str
    wersja: str


def _kwota(nazwa: str, wartosc: Decimal) -> str:
    if wartosc < 0:
        raise DraKeduError(
            f"{nazwa} = {wartosc} zł: kwota ujemna. Typy kwot KEDU nie "
            "dopuszczają minusa, a Załącznik 1 nie mówi, jak zapisać stratę."
        )
    if wartosc != wartosc.quantize(_GROSZ):
        raise DraKeduError(f"{nazwa} = {wartosc}: więcej niż dwa miejsca po przecinku.")
    return f"{wartosc.quantize(_GROSZ):.2f}"


def sprawdz_pesel(pesel: str, data_urodzenia: date) -> None:
    """Cyfra kontrolna i zgodność z datą urodzenia. Komunikaty bez wartości:
    to dana osobowa, a komunikat idzie na stronę."""
    if len(pesel) != 11 or not (pesel.isascii() and pesel.isdigit()):
        raise DraKeduError("PESEL płatnika nie ma 11 cyfr.")
    cyfry = [int(c) for c in pesel]
    if (10 - sum(w * c for w, c in zip(_PESEL_WAGI, cyfry[:10], strict=True)) % 10) % 10 != cyfry[10]:
        raise DraKeduError("PESEL płatnika ma błędną cyfrę kontrolną.")
    miesiac_pola = int(pesel[2:4])
    stulecie = _PESEL_STULECIA.get(miesiac_pola // 20)
    if stulecie is None or (
        stulecie + int(pesel[0:2]), miesiac_pola % 20, int(pesel[4:6])
    ) != (data_urodzenia.year, data_urodzenia.month, data_urodzenia.day):
        raise DraKeduError(
            "Data urodzenia z config.toml [podatnik] nie zgadza się z datą "
            "zakodowaną w PESEL-u płatnika. Popraw jedno z nich."
        )


def sprawdz_okres(okres: str) -> None:
    """Odmowy zależne od samego okresu (format, kwiecień)."""
    if not _OKRES.fullmatch(okres):
        raise DraKeduError(f"Okres {okres!r} nie ma postaci RRRR-MM.")
    if okres.endswith("-04"):
        raise BrakWzoruKEDUError(
            f"DRA za {okres} zawiera roczne rozliczenie składki zdrowotnej "
            "(blok XII), którego generator nie buduje. Wypełnij tę deklarację "
            "w e-Płatniku."
        )


def dochod_do_bloku_xi(dochod_podstawy: Decimal) -> Decimal:
    """Kwota dochodu miesiąca poprzedzającego wpisywana do bloku XI (p2 na
    skali, p6 na liniowym). Przy stracie 0,00, nie kwota ujemna: ZUS, FAQ
    „Zmiany od 2022 r.” (zus.pl, odczyt 03.12.2026): „Jeśli płatnik będzie
    miał stratę to czy przyjmujemy jako dochód kwotę 0 zł? Tak. W polu
    dotyczącym dochodu (dla przedsiębiorcy opodatkowanego na zasadach
    ogólnych) należy wykazać kwotę 0 zł. Natomiast w podstawie wymiaru
    składki – kwotę minimalnego wynagrodzenia.” Podstawę i składkę liczy
    wołający; ta funkcja dotyczy wyłącznie pola dochodu."""
    return max(dochod_podstawy, _ZERO)


def buduj_xml(dane: DaneDRA, *, katalog_xsd: Path) -> bytes:
    """KEDU z jedną deklaracją DRA (numer 01, korekty poza zakresem),
    zwalidowany XSD przed zwróceniem (AGENTS.md, reguła twarda 8).
    Deterministyczny: te same dane dają te same bajty."""
    sprawdz_okres(dane.okres)
    if dane.kod_tytulu[:4] != KOD_UBEZPIECZENIA_ZDROWOTNE or len(dane.kod_tytulu) != 6:
        raise DraKeduError(
            f"Kod tytułu ubezpieczenia {dane.kod_tytulu!r} to nie 05 10 xx. "
            "Generator buduje DRA tylko ze składką zdrowotną, a przy innym "
            "tytule składki społeczne nie są zerowe."
        )
    if dane.forma not in ("liniowy", "skala"):
        raise DraKeduError(f"Forma opodatkowania {dane.forma!r} nie jest obsługiwana.")

    skladka = _kwota("Składka zdrowotna", dane.skladka)
    podstawa = _kwota("Podstawa składki zdrowotnej", dane.podstawa)
    dochod = _kwota(
        "Dochód miesiąca poprzedzającego", dochod_do_bloku_xi(dane.dochod_podstawy)
    )
    zero = _kwota("zero", _ZERO)

    if dane.podstawa < dane.dochod_podstawy:
        raise DraKeduError(
            f"Podstawa {podstawa} zł jest niższa od dochodu {dochod} zł."
        )

    ns = PRZESTRZEN_NAZW

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{ns}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    def _suma(blok: etree._Element, *nazwy: str) -> Decimal:
        wartosci = (blok.findtext(f"{{{ns}}}{n}") for n in nazwy)
        return sum((Decimal(w) for w in wartosci if w is not None), _ZERO)

    root = etree.Element(f"{{{ns}}}KEDU", nsmap={None: ns}, wersja_schematu=WERSJA_SCHEMATU)
    naglowek = el(root, "naglowek.KEDU")
    program = el(naglowek, "program")
    el(program, "producent", dane.producent)
    el(program, "symbol", dane.symbol)
    el(program, "wersja", dane.wersja)

    dra = el(root, "ZUSDRA", id_dokumentu="1")

    blok_i = el(dra, "I")
    el(blok_i, "p1", TERMIN_PRZESYLANIA)
    identyfikator = el(blok_i, "p2")
    el(identyfikator, "p1", "01")
    el(identyfikator, "p2", dane.okres)

    blok_ii = el(dra, "II")
    el(blok_ii, "p1", dane.nip)
    if dane.regon:
        el(blok_ii, "p2", dane.regon)
    el(blok_ii, "p3", dane.pesel)
    el(blok_ii, "p7", dane.nazwisko.upper())
    el(blok_ii, "p8", dane.imie.upper())
    el(blok_ii, "p9", dane.data_urodzenia.isoformat())

    blok_iii = el(dra, "III")
    el(blok_iii, "p1", "1")

    blok_iv = el(dra, "IV")
    for nr in range(1, 38):
        el(blok_iv, f"p{nr}", zero)

    blok_v = el(dra, "V")
    for nr in range(1, 6):
        el(blok_v, f"p{nr}", zero)

    blok_vi = el(dra, "VI")
    el(blok_vi, "p1", zero)
    el(blok_vi, "p2", skladka)
    el(blok_vi, "p3", zero)
    el(blok_vi, "p4", zero)
    # Sumy kontrolne z opisów pól formularza liczone z wpisanych elementów:
    # VI.05 = 01 + 02, VI.07 = 05 - 06 (06 puste),
    # IX.02 = IV.37 + VI.07 + VII.03 + VIII.03 - V.05.
    el(blok_vi, "p5", _kwota("VI.05", _suma(blok_vi, "p1", "p2")))
    el(blok_vi, "p7", _kwota("VI.07", _suma(blok_vi, "p5")))

    blok_vii = el(dra, "VII")
    for nr in range(1, 4):
        el(blok_vii, f"p{nr}", zero)

    blok_viii = el(dra, "VIII")
    el(blok_viii, "p1", "0")
    el(blok_viii, "p2", "0")
    el(blok_viii, "p3", zero)

    blok_ix = el(dra, "IX")
    el(blok_ix, "p1", zero)
    el(
        blok_ix,
        "p2",
        _kwota(
            "IX.02",
            _suma(blok_iv, "p37") + _suma(blok_vi, "p7") + _suma(blok_vii, "p3")
            + _suma(blok_viii, "p3") - _suma(blok_v, "p5"),
        ),
    )

    blok_x = el(dra, "X")
    kod = el(blok_x, "p1")
    el(kod, "p1", dane.kod_tytulu[:4])
    el(kod, "p2", dane.kod_tytulu[4])
    el(kod, "p3", dane.kod_tytulu[5])
    el(blok_x, "p2", zero)
    el(blok_x, "p3", zero)
    el(blok_x, "p4", zero)
    el(blok_x, "p5", podstawa)

    # XI: p1–p4 skala, p5–p8 liniowy; zaznaczona tylko forma miesiąca.
    blok_xi = el(dra, "XI")
    pierwsze = 1 if dane.forma == "skala" else 5
    el(blok_xi, f"p{pierwsze}", "true")
    el(blok_xi, f"p{pierwsze + 1}", dochod)
    el(blok_xi, f"p{pierwsze + 2}", podstawa)
    el(blok_xi, f"p{pierwsze + 3}", skladka)

    # Spójność wpisanych sum ze składką, z której formularz powstał.
    do_zaplaty = _suma(blok_ix, "p2")
    if do_zaplaty != dane.skladka or _suma(blok_xi, f"p{pierwsze + 3}") != do_zaplaty:
        raise DraKeduError(
            f"Sumy DRA za {dane.okres} nie zgadzają się ze składką zdrowotną "
            f"({dane.skladka} zł): do zapłaty IX.02 = {do_zaplaty} zł."
        )

    blok_xiii = el(dra, "XIII")
    el(blok_xiii, "p1", dane.data_wypelnienia.isoformat())

    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="UTF-8")
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise DraNiezgodnaZSchematemError(
            f"KEDU z DRA za {dane.okres} nie przechodzi schematu {PLIK_XSD} — "
            "plik nie powstał:\n  " + "\n  ".join(wynik.bledy[:10])
        )
    return tresc
