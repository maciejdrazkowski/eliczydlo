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
  jednej stawki. Wysokość odsetek ogłasza co pół roku obwieszczenie w
  Monitorze Polskim (art. 11c tej ustawy), a program czyta ją z rejestru
  reguł (`podatki.rejestr_regul`, klucz `odsetki_handlowe_stopa`): okres
  bez ogłoszonego obwieszczenia kończy się odmową, nigdy stawką z pamięci.
  Dzielnik to liczba dni roku kalendarzowego, w którym przypadają dni
  okresu (365 albo 366); fragment nie przekracza 31 grudnia, więc każdy
  fragment dzieli się przez własny rok. Stopa jest roczna, a ustawa
  dzielnika nie określa; praktyka sądowa NIE SPRAWDZONA.
- art. 10 tej ustawy: rekompensata za koszty odzyskiwania należności
  40/70/100 euro według wartości świadczenia pieniężnego (progi 5 000 zł
  i 50 000 zł w brzmieniu tekstu jednolitego), a jej równowartość
  ustala się „przy zastosowaniu średniego kursu euro ogłoszonego przez
  Narodowy Bank Polski ostatniego dnia roboczego miesiąca
  poprzedzającego miesiąc, w którym świadczenie pieniężne stało się
  wymagalne" (ust. 1a). Kurs podaje człowiek (pobrany modułem kursów
  NBP na polecenie), moduł go tylko przelicza i zapisuje w treści
  wezwania razem z numerem tabeli i datą publikacji. Data publikacji
  musi być dniem z ust. 1a: `dzien_kursu_wezwania` ją wylicza, a
  `uslugi.wezwania` odmawia każdej innej.
- `dzien_pobrania_kursu` zwraca pierwszy dzień miesiąca wymagalności:
  moduł kursów NBP (`kursy.nbp.pobierz`) bierze kurs z ostatniego dnia
  roboczego poprzedzającego podany dzień, więc podanie pierwszego dnia
  miesiąca wymagalności daje dokładnie kurs ogłoszony ostatniego dnia
  roboczego miesiąca poprzedzającego wymagalność.

Dokument ma być rzeczowy: stwierdza zaległość, wyliczenie i rachunek do
zapłaty, bez pouczania dłużnika. Treść składa się z bloków
(`bloki_wezwania`), a PDF jest tylko ich układem: testy czytają te same
bloki, które trafiają do druku.
"""

from __future__ import annotations

import calendar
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

from eliczydlo.bledy import FakturyError
from eliczydlo.core.kwoty import kwota_slownie
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy
from eliczydlo.terminarz.swieta import swieta_ustawowe

__all__ = [
    "Blok",
    "DaneWezwania",
    "Odsetki",
    "OkresOdsetek",
    "adres",
    "bloki_wezwania",
    "dzielnik_roku",
    "dzien_kursu_wezwania",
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

_GROSZ = Decimal("0.01")

_CZCIONKI = os.path.join(os.path.dirname(__file__), "czcionki")
_ZWYKLA = "IBMPlexSans-Regular"
_POGRUBIONA = "IBMPlexSans-SemiBold"


def dzielnik_roku(rok: int) -> int:
    """Dzielnik stopy rocznej dla dni roku `rok`: liczba dni roku
    kalendarzowego (366 w roku przestępnym, 365 w pozostałych). Patrz
    docstring modułu."""
    return 366 if calendar.isleap(rok) else 365


@dataclass(frozen=True)
class OkresOdsetek:
    """Ciąg dni o jednej stawce w naliczeniu odsetek."""

    od: date
    do: date
    dni: int
    stopa: Decimal
    kwota: Decimal
    #: Fragment kończy się końcem okna obwieszczenia albo końcem roku
    #: kalendarzowego: dzień po nim ma inną stawkę albo stawkę, której
    #: program jeszcze nie zna.
    koniec_okna: bool

    @property
    def stopa_procent(self) -> str:
        """Stopa do pokazania człowiekowi, np. `14,00%`. Formatuje ją
        usługa, nie trasa strony ani szablon."""
        return _stopa(self.stopa)


@dataclass(frozen=True)
class Odsetki:
    """Naliczone odsetki: okresy jednej stawki i ich suma co do grosza."""

    od: date
    do: date
    dni: int
    okresy: tuple[OkresOdsetek, ...]
    suma: Decimal


def wymagalnosc(termin: date) -> date:
    """Pierwszy dzień opóźnienia. Termin, który kończy się w sobotę albo w dzień ustawowo wolny, upływa
    następnego dnia roboczego (art. 115 Kodeksu cywilnego), a opóźnienie zaczyna się dzień po nim."""
    return przesun_na_dzien_roboczy(termin) + timedelta(days=1)


def odsetki_handlowe(kwota: Decimal, termin: date, na_dzien: date) -> Odsetki:
    """Odsetki ustawowe za opóźnienie w transakcjach handlowych od
    zaległości `kwota` za okres od dnia wymagalności do `na_dzien` —
    włącznie z obu stron (art. 7 ust. 1, patrz docstring modułu).
    `termin` to termin płatności z faktury; wymagalność jest dniem po nim.
    Stawki pochodzą z rejestru reguł; okres, którego obwieszczenie nie
    ogłoszono, kończy się odmową (`PodatkiError`), nigdy stawką z pamięci."""
    dzien_wymagalnosci = wymagalnosc(termin)
    if na_dzien < dzien_wymagalnosci:
        raise ValueError(
            f"Dzień naliczenia {na_dzien.isoformat()} jest przed dniem "
            f"wymagalności {dzien_wymagalnosci.isoformat()} (termin płatności "
            f"{termin.isoformat()}) — odsetek od nieistniejącego "
            "opóźnienia nie naliczy się."
        )
    okresy: list[OkresOdsetek] = []
    suma = Decimal("0.00")
    dzien = dzien_wymagalnosci
    while dzien <= na_dzien:
        regula = rejestr_regul.obowiazujaca(rejestr_regul.ODSETEKI_HANDLOWE_STOPA, dzien)
        stopa = regula.wartosc
        # Fragment kończy się na dniu naliczenia, końcu okna reguły albo
        # 31 grudnia: dzielnik zależy od roku, więc fragment nie przechodzi
        # przez granicę roku.
        koniec = min(na_dzien, date(dzien.year, 12, 31))
        if regula.obowiazuje_do is not None:
            koniec = min(koniec, regula.obowiazuje_do)
        dni = (koniec - dzien).days + 1
        czesci = (
            kwota * stopa * Decimal(dni) / Decimal(dzielnik_roku(dzien.year))
        ).quantize(_GROSZ, rounding=ROUND_HALF_UP)
        koniec_okna = koniec == regula.obowiazuje_do or koniec == date(dzien.year, 12, 31)
        okresy.append(
            OkresOdsetek(
                od=dzien,
                do=koniec,
                dni=dni,
                stopa=stopa,
                kwota=czesci,
                koniec_okna=koniec_okna,
            )
        )
        suma += czesci
        dzien = koniec + timedelta(days=1)
    return Odsetki(
        od=dzien_wymagalnosci,
        do=na_dzien,
        dni=(na_dzien - dzien_wymagalnosci).days + 1,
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


def _ostatni_dzien_roboczy_do(dzien: date) -> date:
    """Najpóźniejszy dzień roboczy nie późniejszy niż `dzien`. Dzień roboczy:
    nie sobota, nie niedziela i nie święto ustawowe — w te dni NBP nie
    ogłasza tabeli kursów."""
    while dzien.weekday() >= 5 or dzien in swieta_ustawowe(dzien.year):
        dzien -= timedelta(days=1)
    return dzien


def dzien_kursu_wezwania(termin: date) -> date:
    """Dzień publikacji tabeli NBP, z której kurs wchodzi do wezwania (art.
    10 ust. 1a): ostatni dzień roboczy miesiąca poprzedzającego miesiąc
    wymagalności. Wymagalność to dzień po terminie płatności, więc termin
    30.06 daje wymagalność 1.07 i dzień ostatniego dnia roboczego czerwca."""
    dzien_wymagalnosci = wymagalnosc(termin)
    pierwszy = date(dzien_wymagalnosci.year, dzien_wymagalnosci.month, 1)
    return _ostatni_dzien_roboczy_do(pierwszy - timedelta(days=1))


def dzien_pobrania_kursu(termin: date) -> date:
    """Dzień, który trzeba podać modułowi kursów NBP, żeby dostać kurs
    z ostatniego dnia roboczego miesiąca poprzedzającego miesiąc
    wymagalności (art. 10 ust. 1a). Wymagalność to dzień po terminie
    płatności, więc liczy się od niej, nie od terminu: termin 30.06 daje
    wymagalność 1.07 i kurs z ostatniego dnia roboczego czerwca.
    Moduł kursów sam zejdzie z publikacji na ostatni dzień roboczy
    poprzedzający podany dzień."""
    dzien_wymagalnosci = wymagalnosc(termin)
    return date(dzien_wymagalnosci.year, dzien_wymagalnosci.month, 1)


def _kwota(wartosc: Decimal) -> str:
    """`1234.5` -> `1 234,50` (spacja niełamliwa jako separator tysięcy)."""
    return f"{wartosc:,.2f}".replace(",", " ").replace(".", ",")


def _dzien(d: date) -> str:
    return d.isoformat()


def _stopa(ulamek: Decimal) -> str:
    return f"{(ulamek * Decimal('100')):.2f}".replace(".", ",") + "%"


def _kurs_tekst(kurs: Decimal | None) -> str:
    """Kurs euro NBP z czterema miejscami po przecinku, jak go ogłasza NBP
    (`4,3200`). `formatuj_kwote` nie nadaje się tu: zaokrągla do grosza
    i pokazałby `4,32`, czyli inną liczbę niż ta, którą przeliczono."""
    if kurs is None:
        return ""
    return f"{kurs:.4f}".replace(".", ",")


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
    #: Dzień wystawienia dokumentu. Termin zapłaty liczy się od niego, a
    #: odsetki tylko do `odsetki.do` (dnia naliczenia).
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


@dataclass(frozen=True)
class Blok:
    """Element dokumentu w kolejności druku. `akapit` ma rolę (`zwykla`,
    `gruba`, `prawa`, `tytul`) i tekst; `odstep` ma wysokość w mm;
    `tabela` ma wiersze komórek (rola, tekst), pierwszy wiersz to nagłówek."""

    rodzaj: str
    rola: str = ""
    tekst: str = ""
    mm: float = 0
    wiersze: tuple[tuple[tuple[str, str], ...], ...] = ()


def _akapit(rola: str, tekst: str) -> Blok:
    return Blok("akapit", rola=rola, tekst=tekst)


def _odstep(mm_: float) -> Blok:
    return Blok("odstep", mm=mm_)


def _dzienne_odsetki(dane: DaneWezwania) -> Decimal:
    """Dzienna kwota odsetek po dniu naliczenia: zaległość razy stawka
    ostatniego okresu przez dzielnik roku tego okresu, co do grosza."""
    ostatni = dane.odsetki.okresy[-1]
    return (
        dane.zaleglosc * ostatni.stopa / Decimal(dzielnik_roku(ostatni.do.year))
    ).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _wiersze_odsetek(dane: DaneWezwania) -> tuple[tuple[tuple[str, str], ...], ...]:
    wiersze: list[tuple[tuple[str, str], ...]] = [(
        ("gruba", "Okres"),
        ("gruba", "Dni"),
        ("gruba", "Stawka roczna"),
        ("gruba", "Kwota"),
    )]
    for okres in dane.odsetki.okresy:
        wiersze.append((
            ("zwykla", f"{_dzien(okres.od)} – {_dzien(okres.do)}"),
            ("prawa", str(okres.dni)),
            ("prawa", okres.stopa_procent),
            ("prawa", f"{_kwota(okres.kwota)} zł"),
        ))
    wiersze.append((
        ("gruba", "Razem odsetki"),
        ("zwykla", ""),
        ("zwykla", ""),
        ("gruba", f"{_kwota(dane.odsetki.suma)} zł"),
    ))
    return tuple(wiersze)


def _zdanie_o_dalszych_odsetkach(dane: DaneWezwania) -> str:
    """Zdanie o odsetkach po dniu naliczenia. Stawka i kwota dzienna są w nim
    tylko wtedy, gdy stawka obowiązuje także po tym dniu. Na końcu okna
    obwieszczenia dzień po naliczeniu ma inną stawkę albo stawkę, której
    program jeszcze nie zna, więc zdanie odsyła do kolejnego obwieszczenia."""
    poczatek = (
        f"Odsetki naliczane są nadal po dniu {_dzien(dane.odsetki.do)}, do dnia zapłaty"
    )
    if dane.odsetki.okresy[-1].koniec_okna:
        return (
            f"{poczatek}. Stawkę na kolejne dni podaje kolejne obwieszczenie "
            "w Monitorze Polskim."
        )
    return (
        f"{poczatek}, według stawki {dane.odsetki.okresy[-1].stopa_procent} rocznie: "
        f"około {_kwota(_dzienne_odsetki(dane))} zł za każdy dzień opóźnienia."
    )


def bloki_wezwania(dane: DaneWezwania) -> tuple[Blok, ...]:
    """Cała treść wezwania w kolejności druku. Zdania o rekompensacie
    pojawiają się tylko przy rekompensacie; bez niej dokument nie mówi
    o kursie euro ani o art. 10."""
    # Usługa zawsze podaje dzień wystawienia (`wystawiono`), więc gałąź bez
    # daty jest tylko zawężeniem typu `date | None` dla mypy.
    if dane.data_wezwania is None:
        miejsce_dnia = dane.miejsce or ""
    elif dane.miejsce:
        miejsce_dnia = f"{dane.miejsce}, dnia {_dzien(dane.data_wezwania)}"
    else:
        miejsce_dnia = f"dnia {_dzien(dane.data_wezwania)}"
    bloki: list[Blok] = [
        _akapit("prawa", miejsce_dnia),
        _odstep(10),
        _akapit("gruba", dane.wierzyciel_nazwa),
        _akapit("zwykla", f"NIP {dane.wierzyciel_nip}"),
        _akapit("zwykla", dane.wierzyciel_adres),
        _odstep(8),
        _akapit("zwykla", "Dłużnik:"),
        _akapit("gruba", dane.dluznik_nazwa),
        _akapit("zwykla", f"NIP {dane.dluznik_nip}"),
        _akapit("zwykla", dane.dluznik_adres),
        _odstep(10),
        _akapit("tytul", "WEZWANIE DO ZAPŁATY"),
        _odstep(6),
        _akapit(
            "zwykla",
            f"Faktura {dane.numer_faktury} z dnia {_dzien(dane.data_wystawienia)} "
            f"na kwotę {_kwota(dane.zaleglosc)} zł nie została zapłacona w terminie "
            f"płatności {_dzien(dane.termin_platnosci)}.",
        ),
        _akapit(
            "zwykla",
            f"Na dzień {_dzien(dane.odsetki.do)} zaległość główna wynosi "
            f"{_kwota(dane.zaleglosc)} zł.",
        ),
        _odstep(4),
        _akapit(
            "zwykla",
            f"Odsetki ustawowe za opóźnienie w transakcjach handlowych za okres "
            f"od {_dzien(dane.odsetki.od)} do {_dzien(dane.odsetki.do)} "
            f"({dane.odsetki.dni} dni):",
        ),
        Blok("tabela", wiersze=_wiersze_odsetek(dane)),
        _odstep(4),
        _akapit("zwykla", _zdanie_o_dalszych_odsetkach(dane)),
        _odstep(4),
    ]
    if dane.rekompensata is not None:
        # Rekompensata bez daty kursu nie powstaje (odmowa w usłudze), więc
        # tu data jest zawsze znana; sprawdzenie zawęża typ, nie zmienia wyniku.
        if dane.kurs_dzien is None:
            raise FakturyError(
                "Rekompensata bez dnia publikacji kursu NBP nie może trafić do dokumentu.",
                kod="wezwanie.brak_dnia_kursu",
            )
        bloki.append(_akapit(
            "zwykla",
            f"Rekompensata za koszty odzyskiwania należności: "
            f"{int(dane.rekompensata_euro or 0)} euro ({dane.rekompensata_prog}) "
            f"przeliczona po średnim kursie euro NBP {_kurs_tekst(dane.kurs)} "
            f"z tabeli {dane.kurs_tabela} z dnia {_dzien(dane.kurs_dzien)} "
            f"wynosi {_kwota(dane.rekompensata)} zł.",
        ))
        bloki.append(_odstep(2))
    bloki.append(_akapit(
        "gruba",
        f"Razem do zapłaty na dzień {_dzien(dane.odsetki.do)}: {_kwota(dane.razem)} zł "
        f"({kwota_slownie(dane.razem)}).",
    ))
    bloki.append(_odstep(4))
    zapis_terminu = (
        f" prosimy dokonać do dnia {_dzien(dane.termin_zaplaty)}"
        if dane.termin_zaplaty
        else ""
    )
    zapis_rekompensaty = " i rekompensatą" if dane.rekompensata is not None else ""
    bloki.append(_akapit(
        "zwykla",
        f"Zapłaty zaległości wraz z odsetkami{zapis_rekompensaty}{zapis_terminu} na rachunek:",
    ))
    bloki.append(_akapit("gruba", dane.rachunek or ""))
    if dane.rachunek_bank:
        bloki.append(_akapit("zwykla", dane.rachunek_bank))
    bloki.append(_odstep(6))
    podstawa = (
        "Podstawa odsetek: art. 4 pkt 3 i art. 7 ustawy z dnia 8 marca 2013 r. "
        "o przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych "
        "(t.j. Dz.U. 2023 poz. 1790). Wysokość odsetek ogłoszona obwieszczeniem "
        "w Monitorze Polskim (art. 11c tej ustawy); stawki za poszczególne "
        "okresy podane w wyliczeniu powyżej."
    )
    if dane.rekompensata is not None:
        podstawa += (
            " Podstawa rekompensaty: art. 10 tej ustawy. Kurs euro: średni kurs "
            "euro ogłoszony przez NBP ostatniego dnia roboczego miesiąca "
            "poprzedzającego miesiąc wymagalności (art. 10 ust. 1a)."
        )
    bloki.append(_akapit("zwykla", podstawa))
    return tuple(bloki)


def adres(l1: str, l2: str) -> str:
    """Dwie linie adresu Podmiotu z dokumentu faktury sklejone w jeden
    napis do bloku adresowego wezwania."""
    czesci = [czesc.strip() for czesc in (l1, l2) if czesc and czesc.strip()]
    return ", ".join(czesci)


def _tabela_odsetek(
    wiersze: tuple[tuple[tuple[str, str], ...], ...],
    style: dict[str, ParagraphStyle],
) -> Table:
    komorki = [
        [Paragraph(escape_html(tekst), style[rola]) for rola, tekst in wiersz]
        for wiersz in wiersze
    ]
    stol = Table(komorki, colWidths=[70 * mm, 20 * mm, 35 * mm, 40 * mm])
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
    return stol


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

    style = {
        "zwykla": styl("wez-tekst", _ZWYKLA, TA_LEFT),
        "prawa": styl("wez-prawa", _ZWYKLA, TA_RIGHT),
        "gruba": styl("wez-gruba", _POGRUBIONA, TA_LEFT, 10.5),
        "tytul": styl("wez-tytul", _POGRUBIONA, TA_CENTER, 14),
    }
    tresc = []
    for blok in bloki_wezwania(dane):
        if blok.rodzaj == "akapit":
            tresc.append(Paragraph(escape_html(blok.tekst), style[blok.rola]))
        elif blok.rodzaj == "odstep":
            tresc.append(Spacer(1, blok.mm * mm))
        else:
            tresc.append(_tabela_odsetek(blok.wiersze, style))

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


def escape_html(tekst: str) -> str:
    """Zamienia znaki, które Paragraph czyta jako znaczniki, na encje."""
    return (
        str(tekst)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
