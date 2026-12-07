"""Wezwanie do zapłaty dla nieopłaconej faktury sprzedaży: odsetki
ustawowe za opóźnienie w transakcjach handlowych i rekompensata za koszty
odzyskiwania należności z ustawy z dnia 8 marca 2013 r. o przeciwdziałaniu
nadmiernym opóźnieniom w transakcjach handlowych (t.j. Dz.U. 2023
poz. 1790).

Podstawa liczb:

- art. 4 pkt 3 lit. b i art. 7 ust. 1 tej ustawy: dłużnikowi, który nie
  jest podmiotem publicznym, wierzycielowi przysługują odsetki ustawowe
  za opóźnienie w transakcjach handlowych „za okres od dnia wymagalności
  świadczenia pieniężnego do dnia zapłaty". Okres liczbowy jest więc
  WLĄCZNIE z obu stron. Dzień wymagalności jest dniem następnym po
  terminie płatności z faktury (w dniu terminu płatność jest jeszcze
  w terminie); pierwszym dniem odsetek jest dzień wymagalności, ostatnim
  dzień naliczenia. Wysokość zaokrągla się co do grosza w każdym okresie
  jednej stawki. Wysokość
  odsetek ogłasza co pół roku obwieszczenie w Monitorze Polskim
  (art. 11c tej ustawy), a program czyta ją z rejestru reguł
  (`podatki.rejestr_regul`, klucz `odsetki_handlowe_stopa`): okres bez
  ogłoszonego obwieszczenia kończy się odmową, nigdy stawką z pamięci.
  Dzielnik 365 wynika z praktyki naliczania stopy rocznej za pełne dni;
  ustawy go nie narzucają.
- art. 10 tej ustawy: rekompensata za koszty odzyskiwania należności
  40/70/100 euro według wartości świadczenia pieniężnego (progi 5 000 zł
  i 50 000 zł w brzmieniu tekstu jednolitego), a jej równowartość
  ustala się „przy zastosowaniu średniego kursu euro ogłoszonego przez
  Narodowy Bank Polski ostatniego dnia roboczego miesiąca
  poprzedzającego miesiąc, w którym świadczenie pieniężne stało się
  wymagalne" (ust. 1a). Kurs podaje człowiek (pobrany modułem kursów
  NBP na polecenie), moduł go tylko przelicza i zapisuje w treści
  wezwania razem z numerem tabeli i datą publikacji.
- `dzien_pobrania_kursu` zwraca pierwszy dzień miesiąca wymagalności:
  moduł kursów NBP (`kursy.nbp.pobierz`) bierze kurs z ostatniego dnia
  roboczego poprzedzającego podany dzień, więc podanie pierwszego dnia
  miesiąca wymagalności daje dokładnie kurs ogłoszony ostatniego dnia
  roboczego miesiąca poprzedzającego wymagalność.

Dokument ma być rzeczowy: stwierdza zaległość, wyliczenie i rachunek do
zapłaty, bez pouczania dłużnika.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from eliczydlo.core.kwoty import formatuj_kwote, kwota_slownie
from eliczydlo.podatki import rejestr_regul

__all__ = [
    "DaneWezwania",
    "Odsetki",
    "OkresOdsetek",
    "adres",
    "dzien_pobrania_kursu",
    "odsetki_handlowe",
    "rekompensata_euro",
    "rekompensata_zl",
]

#: Podstawa progu rekompensaty to WARTOŚĆ ŚWIADCZENIA (brutto zaległej
#: faktury), nie kwota odsetek: art. 10 ust. 1 odwołuje się do „wartości
#: świadczenia pieniężnego".
_PROG_I = Decimal("5000")
_PROG_II = Decimal("50000")

#: Dzielnik stopy rocznej naliczanej za pełne dni. Patrz docstring modułu.
DZIELNIK_DNI = Decimal("365")

_GROSZ = Decimal("0.01")

_CZCIONKI = os.path.join(os.path.dirname(__file__), "czcionki")
_ZWYKLA = "IBMPlexSans-Regular"
_POGRUBIONA = "IBMPlexSans-SemiBold"


@dataclass(frozen=True)
class OkresOdsetek:
    """Ciąg dni o jednej stawce w naliczeniu odsetek."""

    od: date
    do: date
    dni: int
    stopa: Decimal
    kwota: Decimal


@dataclass(frozen=True)
class Odsetki:
    """Naliczone odsetki: okresy jednej stawki i ich suma co do grosza."""

    od: date
    do: date
    dni: int
    okresy: tuple[OkresOdsetek, ...]
    suma: Decimal


def odsetki_handlowe(kwota: Decimal, termin: date, na_dzien: date) -> Odsetki:
    """Odsetki ustawowe za opóźnienie w transakcjach handlowych od
    zaległości `kwota` za okres od dnia wymagalności do `na_dzien` —
    włącznie z obu stron (art. 7 ust. 1, patrz docstring modułu).
    `termin` to termin płatności z faktury; wymagalność jest dniem po nim. Stawki pochodzą z rejestru reguł; okres, którego obwieszczenie
    nie ogłoszono, kończy się odmową (`PodatkiError`), nigdy stawką z
    pamięci."""
    wymagalnosc = termin + timedelta(days=1)
    if na_dzien < wymagalnosc:
        raise ValueError(
            f"Dzień naliczenia {na_dzien.isoformat()} jest przed dniem "
            f"wymagalności {wymagalnosc.isoformat()} (termin płatności "
            f"{termin.isoformat()}) — odsetek od nieistniejącego "
            "opóźnienia nie naliczy się."
        )
    okresy: list[OkresOdsetek] = []
    suma = Decimal("0.00")
    dzien = wymagalnosc
    while dzien <= na_dzien:
        regula = rejestr_regul.obowiazujaca(rejestr_regul.ODSETEKI_HANDLOWE_STOPA, dzien)
        stopa = regula.wartosc
        # Okno reguły jest domknięte z obu stron; koniec fragmentu to
        # koniec okna albo dzień naliczenia, cokolwiek przyjdzie pierwsze.
        koniec = na_dzien if regula.obowiazuje_do is None else min(
            na_dzien, regula.obowiazuje_do
        )
        dni = (koniec - dzien).days + 1
        czesci = (kwota * stopa * Decimal(dni) / DZIELNIK_DNI).quantize(
            _GROSZ, rounding=ROUND_HALF_UP
        )
        okresy.append(
            OkresOdsetek(od=dzien, do=koniec, dni=dni, stopa=stopa, kwota=czesci)
        )
        suma += czesci
        dzien = koniec + timedelta(days=1)
    return Odsetki(
        od=wymagalnosc,
        do=na_dzien,
        dni=(na_dzien - wymagalnosc).days + 1,
        okresy=tuple(okresy),
        suma=suma,
    )



def rekompensata_euro(brutto: Decimal) -> tuple[Decimal, str]:
    """Rekompensata za koszty odzyskiwania należności w EURO i opis progu
    (art. 10 ust. 1): 40 euro, gdy wartość świadczenia nie przekracza
    5 000 zł; 70 euro, gdy jest wyższa niż 5 000 zł, ale niższa niż
    50 000 zł; 100 euro, gdy jest równa lub wyższa od 50 000 zł."""
    if brutto <= _PROG_I:
        return Decimal("40"), "wartość świadczenia nie przekracza 5 000 zł"
    if brutto < _PROG_II:
        return Decimal("70"), (
            "wartość świadczenia jest wyższa niż 5 000 zł, ale niższa "
            "niż 50 000 zł"
        )
    return Decimal("100"), "wartość świadczenia jest równa lub wyższa od 50 000 zł"


def rekompensata_zl(euro: Decimal, kurs: Decimal) -> Decimal:
    """Równowartość rekompensaty w złotych po średnim kursie euro NBP
    (art. 10 ust. 1a), zaokrąglona co do grosza do góry od połówki."""
    return (euro * kurs).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def dzien_pobrania_kursu(termin: date) -> date:
    """Dzień, który trzeba podać modułowi kursów NBP, żeby dostać kurs
    z ostatniego dnia roboczego miesiąca poprzedzającego miesiąc
    wymagalności (art. 10 ust. 1a). Wymagalność to dzień po terminie
    płatności, więc liczy się od niej, nie od terminu: termin 30.06 daje
    wymagalność 1.07 i kurs z ostatniego dnia roboczego czerwca.
    Moduł kursów sam zejdzie z publikacji na ostatni dzień roboczy
    poprzedzający podany dzień."""
    wymagalnosc = termin + timedelta(days=1)
    return date(wymagalnosc.year, wymagalnosc.month, 1)


def _kwota(wartosc: Decimal) -> str:
    """`1234.5` -> `1 234,50` (spacja niełamliwa jako separator tysięcy)."""
    return f"{wartosc:,.2f}".replace(",", " ").replace(".", ",")


def _dzien(d: date) -> str:
    return d.isoformat()


def _stopa(ulamek: Decimal) -> str:
    return f"{(ulamek * Decimal('100')):.2f}".replace(".", ",") + "%"


@dataclass(frozen=True)
class DaneWezwania:
    """Wszystko, co trafia do dokumentu wezwania. Nabywca, sprzedawca,
    numer, daty i rachunek pochodzą z dokumentu faktury (snapshot z
    chwili wystawienia), nie z żywych ustawień."""

    wierzyciel_nazwa: str
    wierzyciel_nip: str
    wierzyciel_adres: str
    dluznik_nazwa: str
    dluznik_nip: str
    dluznik_adres: str
    numer_faktury: str
    data_wystawienia: date
    termin_platnosci: date
    zaleglosc: Decimal
    odsetki: Odsetki
    #: `None`, gdy wezwanie bez rekompensaty.
    rekompensata: Decimal | None = None
    rekompensata_euro: Decimal | None = None
    rekompensata_prog: str | None = None
    kurs: Decimal | None = None
    kurs_tabela: str | None = None
    kurs_dzien: date | None = None
    #: Dzień, do którego wezwanie żąda zapłaty.
    termin_zaplaty: date | None = None
    data_wezwania: date | None = None
    miejsce: str | None = None
    rachunek: str | None = None
    rachunek_bank: str | None = None

    @property
    def razem(self) -> Decimal:
        suma = self.zaleglosc + self.odsetki.suma
        if self.rekompensata is not None:
            suma += self.rekompensata
        return suma


def adres(l1: str, l2: str) -> str:
    """Dwie linie adresu Podmiotu z dokumentu faktury sklejone w jeden
    napis do bloku adresowego wezwania."""
    czesci = [czesc.strip() for czesc in (l1, l2) if czesc and czesc.strip()]
    return ", ".join(czesci)


def zbuduj_pdf(dane: DaneWezwania, sciezka: Path) -> Path:
    """Zapisuje wezwanie do zapłaty jako PDF w układzie pionowym A4. Zapis jest
    atomowy: plik tymczasowy obok celu zastępuje cel (`os.replace`), więc
    zajęty cel (PDF otwarty w czytniku) zostawia poprzedni plik i kończy
    się `OSError` idącym do wołającego."""
    zarejestrowane = pdfmetrics.getRegisteredFontNames()
    for nazwa in (_ZWYKLA, _POGRUBIONA):
        if nazwa not in zarejestrowane:
            pdfmetrics.registerFont(TTFont(nazwa, str(os.path.join(_CZCIONKI, f"{nazwa}.ttf"))))

    def styl(nazwa: str, czcionka: str, wyrownanie: int, rozmiar: float = 9.5) -> ParagraphStyle:
        return ParagraphStyle(
            nazwa,
            fontName=czcionka,
            fontSize=rozmiar,
            leading=rozmiar + 4,
            alignment=wyrownanie,
        )

    zwykla = styl("wez-tekst", _ZWYKLA, TA_LEFT)
    prawa = styl("wez-prawa", _ZWYKLA, TA_RIGHT)
    gruba = styl("wez-gruba", _POGRUBIONA, TA_LEFT, 10.5)
    tytul = styl("wez-tytul", _POGRUBIONA, TA_CENTER, 14)

    miejsce_dnia = (
        f"{dane.miejsce}, dnia {_dzien(dane.data_wezwania)}"
        if dane.miejsce
        else f"dniu {_dzien(dane.data_wezwania)}"
    )
    tresc = [
        # Miejsce i data w prawym górnym rogu.
        Paragraph(miejsce_dnia, prawa),
        Spacer(1, 10 * mm),
        Paragraph(escape_html(dane.wierzyciel_nazwa), gruba),
        Paragraph(f"NIP {dane.wierzyciel_nip}", zwykla),
        Paragraph(escape_html(dane.wierzyciel_adres), zwykla),
        Spacer(1, 8 * mm),
        Paragraph("Dłużnik:", zwykla),
        Paragraph(escape_html(dane.dluznik_nazwa), gruba),
        Paragraph(f"NIP {dane.dluznik_nip}", zwykla),
        Paragraph(escape_html(dane.dluznik_adres), zwykla),
        Spacer(1, 10 * mm),
        Paragraph("WEZWANIE DO ZAPŁATY", tytul),
        Spacer(1, 6 * mm),
    ]

    zdanie_opoznienia = (
        f"Faktura {dane.numer_faktury} z dnia {_dzien(dane.data_wystawienia)} "
        f"na kwotę {_kwota(dane.zaleglosc)} zł nie została zapłacona w terminie "
        f"płatności {_dzien(dane.termin_platnosci)}."
    )
    tresc.append(Paragraph(escape_html(zdanie_opoznienia), zwykla))
    tresc.append(Paragraph(
        escape_html(
            f"Na dzień {_dzien(dane.odsetki.do)} zaległość główna wynosi "
            f"{_kwota(dane.zaleglosc)} zł."
        ),
        zwykla,
    ))
    tresc.append(Spacer(1, 4 * mm))

    opis_odsetek = (
        f"Odsetki ustawowe za opóźnienie w transakcjach handlowych za okres "
        f"od {_dzien(dane.odsetki.od)} do {_dzien(dane.odsetki.do)} "
        f"({dane.odsetki.dni} dni):"
    )
    tresc.append(Paragraph(escape_html(opis_odsetek), zwykla))
    wiersze = [[
        Paragraph("Okres", gruba),
        Paragraph("Dni", gruba),
        Paragraph("Stawka roczna", gruba),
        Paragraph("Kwota", gruba),
    ]]
    for okres in dane.odsetki.okresy:
        wiersze.append([
            Paragraph(f"{_dzien(okres.od)} – {_dzien(okres.do)}", zwykla),
            Paragraph(str(okres.dni), prawa),
            Paragraph(_stopa(okres.stopa), prawa),
            Paragraph(f"{_kwota(okres.kwota)} zł", prawa),
        ])
    wiersze.append([
        Paragraph("Razem odsetki", gruba),
        Paragraph("", zwykla),
        Paragraph("", zwykla),
        Paragraph(f"{_kwota(dane.odsetki.suma)} zł", gruba),
    ])
    stol = Table(wiersze, colWidths=[70 * mm, 20 * mm, 35 * mm, 40 * mm])
    stol.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#9AA0AA")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EAEE")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8EAEE")),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    tresc.append(stol)
    tresc.append(Spacer(1, 4 * mm))

    if dane.rekompensata is not None:
        zdanie_rekompensaty = (
            f"Rekompensata za koszty odzyskiwania należności: "
            f"{int(dane.rekompensata_euro)} euro ({dane.rekompensata_prog}) "
            f"przeliczona po średnim kursie euro NBP {_kurs_tekst(dane.kurs)} "
            f"z tabeli {dane.kurs_tabela} z dnia {_dzien(dane.kurs_dzien)} "
            f"wynosi {_kwota(dane.rekompensata)} zł."
        )
        tresc.append(Paragraph(escape_html(zdanie_rekompensaty), zwykla))
        tresc.append(Spacer(1, 2 * mm))

    tresc.append(Paragraph(
        escape_html(
            f"Razem do zapłaty: {_kwota(dane.razem)} zł "
            f"({kwota_slownie(dane.razem)})."
        ),
        gruba,
    ))
    tresc.append(Spacer(1, 4 * mm))
    tresc.append(Paragraph(
        escape_html(
            f"Zapłaty zaległości wraz z odsetkami"
            + (" i rekompensatą" if dane.rekompensata is not None else "")
            + (f" prosimy dokonać do dnia {_dzien(dane.termin_zaplaty)}" if dane.termin_zaplaty else "")
            + " na rachunek:"
        ),
        zwykla,
    ))
    tresc.append(Paragraph(escape_html(dane.rachunek or ""), gruba))
    if dane.rachunek_bank:
        tresc.append(Paragraph(escape_html(dane.rachunek_bank), zwykla))
    tresc.append(Spacer(1, 6 * mm))
    tresc.append(Paragraph(
        escape_html(
            "Podstawa odsetek i rekompensaty: art. 4 pkt 3, art. 7 i art. 10 "
            "ustawy z dnia 8 marca 2013 r. o przeciwdziałaniu nadmiernym "
            "opóźnieniom w transakcjach handlowych (t.j. Dz.U. 2023 "
            "poz. 1790). Wysokość odsetek ogłoszona obwieszczeniem "
            "w Monitorze Polskim (art. 11c tej ustawy); stawki za poszczególne "
            "okresy podane w wyliczeniu powyżej. Kurs euro rekompensaty: "
            "średni kurs euro ogłoszony przez NBP ostatniego dnia roboczego "
            "miesiąca poprzedzającego miesiąc wymagalności (art. 10 ust. 1a)."
        ),
        zwykla,
    ))

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    dokument = SimpleDocTemplate(
        str(tymczasowy),
        pagesize=A4,
        leftMargin=25 * mm,
        rightMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        title=f"Wezwanie do zapłaty — faktura {dane.numer_faktury}",
        invariant=1,
    )
    try:
        dokument.build(tresc)
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise
    return sciezka


def _kurs_tekst(kurs: Decimal | None) -> str:
    """Kurs do zdania o rekompensacie: przecinek dziesiętny, jak w
    propozycji modułu kursów."""
    if kurs is None:
        return ""
    return formatuj_kwote(kurs)


def escape_html(tekst: str) -> str:
    """Zamienia znaki, które Paragraph czyta jako znaczniki, na encje."""
    return (
        str(tekst)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
