"""Działy na pasku i miejsce każdej grupy menu: dział, sekcja otwartego działu albo strona Więcej.

Każda nazwa `Menu.grupa` ma dokładnie jedno miejsce w `GRUPY`. Jedno dodatkowe wejście daje `DODATKOWE_WIECEJ`.
Moduł niczego nie porównuje po formie firmy: forma wchodzi do menu tylko przez `dostepnosc` i `widoczne`.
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

    from eliczydlo.operacje.deklaracja import Menu, Operacja
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.wybor import Dostepnosc
    from eliczydlo.strona.ekrany import Ekran


class Dzial(Enum):
    # Kolejność członków to kolejność działów na pasku
    DZIS = "Dziś"
    SPRZEDAZ = "Sprzedaż"
    ZAKUPY = "Zakupy"
    ROZLICZENIE = "Rozliczenie"
    DORADCA = "Doradca"

    @property
    def ikona(self) -> str:
        return _IKONY[self]


_IKONY: dict[Dzial, str] = {
    Dzial.DZIS: "dzis",
    Dzial.SPRZEDAZ: "sprzedaz",
    Dzial.ZAKUPY: "zakupy",
    Dzial.ROZLICZENIE: "rozliczenie",
    Dzial.DORADCA: "doradca",
}

# Rzadsze pozycje działu Rozliczenie stoją zwinięte na dole ekranu, pod główną listą
_WIECEJ_W_ROZLICZENIU = "Więcej w dziale Rozliczenie"


@dataclass(frozen=True, slots=True)
class Miejsce:
    # Dział, w którym stoi grupa, albo None, gdy grupa stoi na stronie Więcej
    dzial: Dzial | None
    # Nagłówek sekcji; pusty napis to główna lista działu
    tytul: str
    # Ikona pozycji na tym miejscu; pusta, gdy pozycja nie ma ikony
    ikona: str = ""


@dataclass(frozen=True, slots=True)
class PozycjaDzialu:
    # Dział None oznacza stronę Więcej, bo jej sekcje nie należą do żadnego działu
    dzial: Dzial | None
    grupa: str
    kolejnosc: int
    # Nazwa operacji albo ekranu, którą pokazuje menu
    nazwa: str
    # Adres bez parametru miesiąca: `/op/<modul>/<nazwa>` albo adres ekranu
    adres: str
    stan: Stan
    # Komunikat odmowy, pusty przy LICZY
    powod: str


# Każda grupa menu z rejestru i z ekranów ma tu dokładnie jedno miejsce
GRUPY: dict[str, Miejsce] = {
    "Dziś": Miejsce(Dzial.DZIS, ""),
    "Sprzedaż": Miejsce(Dzial.SPRZEDAZ, ""),
    "Zakupy": Miejsce(Dzial.ZAKUPY, ""),
    "Miesiąc": Miejsce(Dzial.ROZLICZENIE, ""),
    "Podatki": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "PIT": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "CIT": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Podatki spółki": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "VAT i JPK": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "ZUS": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Bank": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
    "Rozrachunki": Miejsce(Dzial.ROZLICZENIE, _WIECEJ_W_ROZLICZENIU),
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
    "Ustawienia": Miejsce(None, "Firma"),
    "Firma": Miejsce(None, "Firma"),
}

# Makieta pokazuje Bank także na stronie Więcej, więc ta grupa ma drugie, dodatkowe wejście
DODATKOWE_WIECEJ: dict[str, Miejsce] = {
    "Bank": Miejsce(None, "Bank", "bank"),
}

_KOLEJNOSC_DZIALOW: dict[Dzial, int] = {dzial: indeks for indeks, dzial in enumerate(Dzial)}
# Kolejność słownika to kolejność grup w menu, więc przy równej kolejności wygrywa grupa, która stoi wcześniej
_KOLEJNOSC_GRUP: dict[str, int] = {nazwa: indeks for indeks, nazwa in enumerate(GRUPY)}


def adres_operacji(klucz: str) -> str:
    # Ta sama trasa służy pokazaniu formularza (GET) i zapisowi (POST), więc menu wskazuje ją jednakowo
    modul, _, nazwa = klucz.partition(".")
    return f"/op/{modul}/{nazwa}"


def miejsce(grupa: str) -> Miejsce:
    try:
        return GRUPY[grupa]
    except KeyError:
        raise ValueError(f"Grupa menu „{grupa}” nie ma miejsca w działach ani na stronie Więcej.") from None


def miejsce_pozycji(pozycja: PozycjaDzialu) -> Miejsce:
    # Pozycja na stronie Więcej z drugim wejściem (Bank) ma miejsce z `DODATKOWE_WIECEJ`, a nie z `GRUPY`
    if pozycja.dzial is None and pozycja.grupa in DODATKOWE_WIECEJ:
        return DODATKOWE_WIECEJ[pozycja.grupa]
    return GRUPY[pozycja.grupa]


def indeks_grupy(grupa: str) -> int:
    # Miejsce grupy w krotce rozstrzyga remis kolejności, bo `GRUPY` stoi w kolejności menu
    return _KOLEJNOSC_GRUP[grupa]


def _stan(k: Kontekst, dzien: date, dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None) -> tuple[Stan, str]:
    # Operacja bez warunku jest zawsze do policzenia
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
    miejsca = [miejsce(menu.grupa)]
    if menu.grupa in DODATKOWE_WIECEJ:
        miejsca.append(DODATKOWE_WIECEJ[menu.grupa])
    return [
        PozycjaDzialu(
            dzial=m.dzial,
            grupa=menu.grupa,
            kolejnosc=menu.kolejnosc,
            nazwa=nazwa,
            adres=adres,
            stan=stan,
            powod=powod,
        )
        for m in miejsca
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


def _wymienione[D, W, R, P](op: Operacja[D, W, R, P]) -> set[str]:
    # Operacje, do których prowadzi pozycja menu jeden poziom niżej: dodaj, czynność wiersza i po niepewnym
    wynik = set(op.po_niepewnym)
    if isinstance(op.wynik, WynikLista):
        if op.wynik.dodaj:
            wynik.add(op.wynik.dodaj)
        wynik.update(czynnosc.operacja for czynnosc in op.wynik.czynnosci)
    return wynik


def dzial_adresu(adres: str, rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> Dzial | None:
    # Najpierw pozycja o tym adresie, potem operacja bez menu, którą wymienia pozycja menu, i na końcu ekran z nią
    for op in rejestr.wszystkie():
        if op.menu is not None and adres_operacji(op.klucz) == adres:
            return miejsce(op.menu.grupa).dzial
    for ekran in ekrany:
        if ekran.menu is not None and ekran.adres == adres:
            return miejsce(ekran.menu.grupa).dzial
    # Operacja z ekranem jest pod tym adresem też wtedy, gdy formularz pokazuje ekran, np. `/pcc/czynnosc`
    bez_menu = {op.klucz for op in rejestr.wszystkie() if adres_operacji(op.klucz) == adres or op.ekran == adres}
    for op in rejestr.wszystkie():
        if op.menu is not None and bez_menu & _wymienione(op):
            return miejsce(op.menu.grupa).dzial
    for ekran in ekrany:
        if ekran.menu is not None and bez_menu & set(ekran.operacje):
            return miejsce(ekran.menu.grupa).dzial
    return None


def nieznane_grupy(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Nazwa spoza GRUPY nie ma miejsca, więc menu nie może jej pokazać
    grupy = {op.menu.grupa for op in rejestr.wszystkie() if op.menu is not None}
    grupy |= {ekran.menu.grupa for ekran in ekrany if ekran.menu is not None}
    return tuple(sorted(grupy - GRUPY.keys()))
