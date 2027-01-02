"""Miesiąc i rok ramy strony: jedyne miejsce, które czyta parametr `miesiac` i ocenia adres `powrot`.

Miesiąc z adresu, domyślny miesiąc firmy, rok rozliczany i odsyłacze ramy stoją tutaj, żeby ramka,
trasy operacji i ekran wyboru miesiąca liczyły to samo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode

from eliczydlo.moduly.ksiegi import usluga as usluga_ksiegi
from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.strona.dzialy import adres_operacji

if TYPE_CHECKING:
    from datetime import date

    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import Ekran

# Zakres miesięcy, które program przyjmuje w adresie; poza nim nie ma danych ani ekranów
_NAJSTARSZY = (2000, 1)
_NAJNOWSZY = (2100, 12)
_MIESIAC = re.compile(r"(\d{4})-(\d{2})")


@dataclass(frozen=True, slots=True)
class Przejscia:
    # Adres, na który wraca wybór miesiąca, i sąsiednie miesiące z tym samym adresem
    powrot: str
    poprzedni: str
    nastepny: str
    adres_okresow: str


def miesiac_z_adresu(tekst: str, dzis: date) -> Okres:
    # Pusty parametr to miesiąc przed bieżącym, bo bieżący zwykle nie jest jeszcze zamknięty
    if not tekst:
        return _miesiac_przed(dzis)
    dopasowanie = _MIESIAC.fullmatch(tekst)
    if dopasowanie is None:
        raise _zly_miesiac(tekst)
    rok, miesiac = int(dopasowanie.group(1)), int(dopasowanie.group(2))
    if not _NAJSTARSZY <= (rok, miesiac) <= _NAJNOWSZY or not 1 <= miesiac <= 12:
        raise _zly_miesiac(tekst)
    return Okres.miesiac(rok, miesiac)


def miesiac_domyslny(k: Kontekst) -> Okres:
    przed = _miesiac_przed(k.zegar.dzis())
    try:
        poczatek = usluga_firma.poczatek_dzialalnosci(k)
    except Odmowa:
        # Bez początku działalności nie ma czego ograniczać, więc zostaje miesiąc przed bieżącym
        return przed
    # Firma założona w tym miesiącu nie ma jeszcze poprzedniego miesiąca do rozliczenia
    poczatkowy = Okres.miesiac(poczatek.year, poczatek.month)
    return poczatkowy if poczatkowy.od > przed.od else przed


def miesiac_strony(k: Kontekst, parametry: tuple[tuple[str, str], ...]) -> Okres:
    # Jedno wejście dla ramy, ekranów i tras operacji, żeby każda strona liczyła miesiąc tak samo
    tekst = dict(parametry).get("miesiac", "")
    if tekst:
        return miesiac_z_adresu(tekst, k.zegar.dzis())
    return miesiac_domyslny(k)


def rok_rozliczany(k: Kontekst, miesiac: Okres) -> Okres:
    # Rok ustala księga obowiązująca w ostatnim dniu miesiąca, bo tak liczy się wykonanie tego miesiąca
    dzien = miesiac.do
    if k.firma.na_dzien(dzien).ksiega is Ksiega.KSIEGI_RACHUNKOWE:
        return usluga_ksiegi.okres_obrotowy_na_dzien(k, dzien).okres
    return Okres.rok(dzien.year)


def z_miesiacem(adres: str, miesiac: Okres) -> str:
    # Miesiąc stoi pierwszy, a wiersz z poprzedniego miesiąca i jego parametry odpadają; szukanie i filtr zostają
    sciezka, _, zapytanie = adres.partition("?")
    pary = [("miesiac", _tekst(miesiac))]
    pary.extend((klucz, wartosc) for klucz, wartosc in parse_qsl(zapytanie, keep_blank_values=True) if klucz not in ("miesiac", "wybrany"))
    return f"{sciezka}?{urlencode(pary)}"


def dozwolony_powrot(adres: str, rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> bool:
    # Stronę główną wolno wskazać zawsze, bo tam program sam wybiera pierwszy ekran
    if adres == "/":
        return True
    # `//` i `/\` przeglądarka czyta jako adres zewnętrzny, więc takie adresy odpadają od razu
    if not adres.startswith("/") or adres[1:2] in ("/", "\\"):
        return False
    sciezka = adres.partition("?")[0]
    if any(ekran.adres == sciezka for ekran in ekrany):
        return True
    return any(adres_operacji(op.klucz) == sciezka for op in rejestr.wszystkie())


def przejscia(adres: str, miesiac: Okres, rejestr: Rejestr, ekrany: tuple[Ekran, ...], *, bez_wyboru: bool) -> Przejscia:
    # Adres bez miejsca w rejestrze nie ma do czego wracać, więc wybór miesiąca wraca na stronę główną bez strzałek
    w_rejestrze = adres != "/" and dozwolony_powrot(adres, rejestr, ekrany)
    powrot = adres if w_rejestrze else "/"
    if bez_wyboru:
        # Na ekranie Dziś miesiąca nie wybiera się, więc nie ma ani odsyłacza, ani strzałek
        return Przejscia(powrot="/", poprzedni="", nastepny="", adres_okresow="")
    poprzedni = _sasiad(miesiac, -1)
    nastepny = _sasiad(miesiac, 1)
    return Przejscia(
        powrot=powrot,
        poprzedni=z_miesiacem(adres, poprzedni) if w_rejestrze and poprzedni is not None else "",
        nastepny=z_miesiacem(adres, nastepny) if w_rejestrze and nastepny is not None else "",
        adres_okresow=f"/okres?{urlencode((('miesiac', _tekst(miesiac)), ('powrot', powrot)))}",
    )


def _zly_miesiac(tekst: str) -> Odmowa:
    return Odmowa(
        kod="strona.zly_miesiac",
        komunikat=f"„{tekst}” nie jest miesiącem.",
        co_dalej="Wpisz miesiąc w formie RRRR-MM, np. 2026-11.",
    )


def _miesiac_przed(dzis: date) -> Okres:
    rok, miesiac = (dzis.year, dzis.month - 1) if dzis.month > 1 else (dzis.year - 1, 12)
    return Okres.miesiac(rok, miesiac)


def _sasiad(miesiac: Okres, krok: int) -> Okres | None:
    rok, nr = miesiac.od.year, miesiac.od.month + krok
    if nr == 0:
        rok, nr = rok - 1, 12
    elif nr == 13:
        rok, nr = rok + 1, 1
    if not _NAJSTARSZY <= (rok, nr) <= _NAJNOWSZY:
        return None
    return Okres.miesiac(rok, nr)


def _tekst(miesiac: Okres) -> str:
    return f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
