"""Działy menu: do którego działu i na którym miejscu trafia każda pozycja oraz które grupy menu nie mają miejsca.

`GRUPY` mówi, w jakim dziale albo w której sekcji strony Więcej stoi każda `Menu.grupa`. Bank ma drugie wejście
przez `DODATKOWE_WIECEJ`. Moduł niczego nie liczy poza stanem pozycji, który bierze z operacji i ekranów.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.wybor import Stan

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date

    from eliczydlo.operacje.deklaracja import Menu
    from eliczydlo.operacje.rejestr import OperacjaRejestru, Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.wybor import Dostepnosc
    from eliczydlo.strona.ekrany import Ekran


class Dzial(Enum):
    DZIS = "Dziś"
    SPRZEDAZ = "Sprzedaż"
    ZAKUPY = "Zakupy"
    ROZLICZENIE = "Rozliczenie"
    DORADCA = "Doradca"


@dataclass(frozen=True, slots=True)
class Miejsce:
    dzial: Dzial | None  # None = strona Więcej
    tytul: str  # nagłówek sekcji; pusty napis = główna lista działu
    ikona: str = ""


@dataclass(frozen=True, slots=True)
class PozycjaDzialu:
    dzial: Dzial | None  # None = strona Więcej, bo sekcje Więcej nie należą do działu
    grupa: str
    kolejnosc: int
    nazwa: str  # Operacja.nazwa albo Ekran.nazwa
    adres: str  # /op/<modul>/<nazwa> albo Ekran.adres
    stan: Stan  # silnik.wybor.Stan
    powod: str  # komunikat odmowy, pusty przy LICZY


# Kolejność słownika to kolejność grup w menu, więc przy równej kolejności wygrywa grupa, która stoi wcześniej.
GRUPY: dict[str, Miejsce] = {
    "Dziś": Miejsce(Dzial.DZIS, ""),
    "Sprzedaż": Miejsce(Dzial.SPRZEDAZ, ""),
    "Zakupy": Miejsce(Dzial.ZAKUPY, ""),
    "Miesiąc": Miejsce(Dzial.ROZLICZENIE, ""),
    "Podatki": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "PIT": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "CIT": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "Podatki spółki": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "VAT i JPK": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "ZUS": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "Bank": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "Rozrachunki": Miejsce(Dzial.ROZLICZENIE, "Więcej w dziale Rozliczenie"),
    "Doradca": Miejsce(Dzial.DORADCA, ""),
    "Księga": Miejsce(None, "Księga"),
    "Ryczałt": Miejsce(None, "Księga"),
    "Księgi": Miejsce(None, "Księga"),
    "Kontrola ksiąg": Miejsce(None, "Księga"),
    "Płace": Miejsce(None, "Pracownicy"),
    "Środki trwałe": Miejsce(None, "Sprzęt i samochody"),
    "Kontrahenci": Miejsce(None, "Klienci i sprzedawcy"),
    "Urząd": Miejsce(None, "Rok i urzędy"),
    "Rok i urzędy": Miejsce(None, "Rok i urzędy"),
    "Firma": Miejsce(None, "Firma"),
    "Ustawienia": Miejsce(None, "Firma"),
}

# Bank ma drugie wejście na stronie Więcej, obok działu Rozliczenie, bo tak pokazuje makieta
DODATKOWE_WIECEJ: dict[str, Miejsce] = {
    "Bank": Miejsce(None, "Bank"),
}

_KOLEJNOSC_DZIALOW: dict[Dzial, int] = {dzial: indeks for indeks, dzial in enumerate(Dzial)}
_KOLEJNOSC_GRUP: dict[str, int] = {nazwa: indeks for indeks, nazwa in enumerate(GRUPY)}


def adres_operacji(klucz: str) -> str:
    # Ta sama trasa służy pokazaniu formularza (GET) i zapisowi (POST), więc menu wskazuje ją jednakowo
    modul, _, nazwa = klucz.partition(".")
    return f"/op/{modul}/{nazwa}"


def indeks_grupy(grupa: str) -> int:
    # Miejsce grupy w krotce rozstrzyga remis kolejności, bo `GRUPY` stoi w kolejności menu
    return _KOLEJNOSC_GRUP[grupa]


def _klucz_z_adresu(adres: str) -> str | None:
    # Odwrotność `adres_operacji`: adres spoza `/op/` nie jest operacją
    prefiks = "/op/"
    if not adres.startswith(prefiks):
        return None
    modul, kreska, nazwa = adres[len(prefiks) :].partition("/")
    return f"{modul}.{nazwa}" if kreska and nazwa else None


def _miejsce_grupy(grupa: str) -> Miejsce:
    # Grupa bez miejsca to błąd programu, a nie pozycja do ukrycia
    try:
        return GRUPY[grupa]
    except KeyError:
        raise ValueError(f"Grupa menu „{grupa}” nie ma miejsca w GRUPY.") from None


def _stan(k: Kontekst, dzien: date, dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None) -> tuple[Stan, str]:
    if dostepnosc is None:
        return Stan.LICZY, ""
    try:
        wynik = dostepnosc(k, dzien)
    except Odmowa as odmowa:
        # Odmowa modułu to pozycja, która jest, ale nie działa; inny wyjątek to błąd programu i idzie dalej
        return Stan.NIEOBSLUGIWANE, odmowa.komunikat
    if wynik.stan is Stan.NIEOBSLUGIWANE and wynik.odmowa is not None:
        return Stan.NIEOBSLUGIWANE, wynik.odmowa.komunikat
    return wynik.stan, ""


def _miejsca(
    k: Kontekst,
    dzien: date,
    menu: Menu,
    nazwa: str,
    adres: str,
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None,
) -> list[PozycjaDzialu]:
    # Pozycja ukryta przez `widoczne` nie ma stanu do pokazania, więc nie liczy się wcale
    if menu.widoczne is not None and not menu.widoczne(k):
        return []
    stan, powod = _stan(k, dzien, dostepnosc)
    if stan is Stan.NIE_DOTYCZY:
        return []
    miejsca = [_miejsce_grupy(menu.grupa)]
    if menu.grupa in DODATKOWE_WIECEJ:
        miejsca.append(DODATKOWE_WIECEJ[menu.grupa])
    return [
        PozycjaDzialu(
            dzial=miejsce.dzial,
            grupa=menu.grupa,
            kolejnosc=menu.kolejnosc,
            nazwa=nazwa,
            adres=adres,
            stan=stan,
            powod=powod,
        )
        for miejsce in miejsca
    ]


def _klucz_sortowania(pozycja: PozycjaDzialu) -> tuple[int, int, int, str]:
    # Strona Więcej stoi za wszystkimi działami, a w działach liczy się miejsce grupy, potem kolejność i adres
    dzial = len(Dzial) if pozycja.dzial is None else _KOLEJNOSC_DZIALOW[pozycja.dzial]
    return (dzial, indeks_grupy(pozycja.grupa), pozycja.kolejnosc, pozycja.adres)


def pozycje(k: Kontekst, dzien: date, rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[PozycjaDzialu, ...]:
    wynik: list[PozycjaDzialu] = []
    for op in rejestr.wszystkie():
        if op.menu is None:
            continue
        wynik.extend(_miejsca(k, dzien, op.menu, op.nazwa, adres_operacji(op.klucz), op.dostepnosc))
    for ekran in ekrany:
        if ekran.menu is None:
            continue
        # Ekran nie ma własnego warunku: stan i powód bierze z pierwszej operacji, którą Ekran zawsze ma
        dostepnosc = rejestr.operacja(ekran.operacje[0]).dostepnosc
        wynik.extend(_miejsca(k, dzien, ekran.menu, ekran.nazwa, ekran.adres, dostepnosc))
    return tuple(sorted(wynik, key=_klucz_sortowania))


def _wymienia(op: OperacjaRejestru, klucz: str) -> bool:
    # Operacja, którą lista albo jej czynność otwiera, jest osiągalna z tej pozycji menu (jeden poziom)
    if klucz in op.po_niepewnym:
        return True
    wynik = op.wynik
    if isinstance(wynik, WynikLista):
        return wynik.dodaj == klucz or any(czynnosc.operacja == klucz for czynnosc in wynik.czynnosci)
    return False


def dzial_adresu(adres: str, rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> Dzial | None:
    # Najpierw pozycja o tym adresie, bo ona mówi, gdzie stoi
    for op in rejestr.wszystkie():
        if op.menu is not None and adres_operacji(op.klucz) == adres:
            return _miejsce_grupy(op.menu.grupa).dzial
    for ekran in ekrany:
        if ekran.menu is not None and ekran.adres == adres:
            return _miejsce_grupy(ekran.menu.grupa).dzial
    klucz = _klucz_z_adresu(adres)
    if klucz is None:
        return None
    # Operacja bez menu otwiera się z pierwszej pozycji menu, która ją wymienia
    for op in rejestr.wszystkie():
        if op.menu is not None and _wymienia(op, klucz):
            return _miejsce_grupy(op.menu.grupa).dzial
    for ekran in ekrany:
        if ekran.menu is not None and klucz in ekran.operacje:
            return _miejsce_grupy(ekran.menu.grupa).dzial
    return None


def nieznane_grupy(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    grupy = [op.menu.grupa for op in rejestr.wszystkie() if op.menu is not None]
    grupy.extend(ekran.menu.grupa for ekran in ekrany if ekran.menu is not None)
    return tuple(dict.fromkeys(grupa for grupa in grupy if grupa not in GRUPY))
