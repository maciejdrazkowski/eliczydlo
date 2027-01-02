"""Kwoty w silniku: `Decimal` w złotych, zaokrąglenia z przepisów i napisy dla człowieka.

W bazie kwota jest w groszach (`INTEGER`), a tutaj w złotych. Zaokrąglenie wybiera przepis,
więc każdy rodzaj ma osobną nazwę i osobną regułę.
"""

from __future__ import annotations

import re
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum, auto
from typing import TypeGuard, assert_never

from eliczydlo.silnik.odmowa import Odmowa


class Jednostka(Enum):
    ZL = auto()
    EUR = auto()
    ZL_ZA_EUR = auto()
    WALUTA = auto()
    ZL_ZA_WALUTE = auto()
    WALUTA_ZA_EUR = auto()
    ULAMEK = auto()
    DNI = auto()
    MIESIACE = auto()
    LATA = auto()
    GODZINY = auto()
    SZTUKI = auto()
    METRY_KWADRATOWE = auto()
    KILOMETRY = auto()
    KILOGRAMY = auto()
    LITRY = auto()
    # Liczba bez jednostki, np. średnioroczna liczba osób albo godzin: ułamek jest dopuszczalny.
    LICZBA = auto()


class Zaokraglenie(Enum):
    ZLOTY_OD_50_GR = auto()
    GROSZ_OD_POLOWY = auto()
    GROSZ_W_GORE = auto()
    GROSZ_W_DOL = auto()
    PROCENT_W_GORE = auto()
    DZIESIEC_GROSZY_W_DOL = auto()
    TYSIAC_ZL_OD_POLOWY = auto()
    SETNA_PROCENTA_OD_POLOWY = auto()
    JEDNOSC_OD_POLOWY = auto()


_KOD_KWOTY = "kwoty.nieprawidlowa_kwota"
_CO_DALEJ_KWOTY = "Wpisz kwotę liczbą, np. „1 234,56”."
_GROSZ = Decimal("0.01")
#: Spacja zwykła i niełamliwa. Kopiowanie z arkusza wstawia właśnie te znaki.
_SPACJE = (" ", "\u00a0", "\u202f")
#: Kropka z trzema cyframi po niezerowej części całkowitej może być tysiącami albo ułamkiem.
#: Program tego nie zgaduje.
_KROPKA_TYSIECY = re.compile(r"[-+]?[1-9]\d{0,2}\.\d{3}")
#: Znaki, które `Decimal` przyjmie, choć nie są częścią zapisu kwoty.
_ZNAKI_SPOZA_KWOTY = frozenset("eE_")


def kwota_z_tekstu(tekst: str) -> Decimal:
    """Zamienia napis wpisany przez człowieka na kwotę w złotych.

    Spacje są separatorem tysięcy, przecinek albo kropka oddziela grosze. Zapis „1.500” jest odrzucany.
    """
    oczyszczony = tekst.strip()
    for spacja in _SPACJE:
        oczyszczony = oczyszczony.replace(spacja, "")
    if not oczyszczony:
        raise Odmowa(kod=_KOD_KWOTY, komunikat="Podaj kwotę, pole nie może być puste.", co_dalej=_CO_DALEJ_KWOTY)
    if _KROPKA_TYSIECY.fullmatch(oczyszczony):
        raise Odmowa(
            kod=_KOD_KWOTY,
            komunikat=(
                f"„{tekst}” można czytać na dwa sposoby. Tysiące wpisz bez kropki "
                f"(„{oczyszczony.replace('.', '')}”), a ułamek z przecinkiem "
                f"(„{oczyszczony.replace('.', ',')}”)."
            ),
            co_dalej=_CO_DALEJ_KWOTY,
        )
    znormalizowany = oczyszczony.replace(",", ".")
    if any(znak in _ZNAKI_SPOZA_KWOTY for znak in znormalizowany):
        raise _nieprawidlowa(tekst)
    try:
        wartosc = Decimal(znormalizowany)
    except InvalidOperation:
        raise _nieprawidlowa(tekst) from None
    if not wartosc.is_finite():
        raise _nieprawidlowa(tekst)
    return wartosc


def na_grosze(kwota: Decimal) -> int:
    """Kwota w groszach do zapisu w bazie. Ułamek grosza to błąd programu, bo nic go nie zaokrągla."""
    grosze = kwota.scaleb(2)
    if not grosze.is_finite() or grosze != grosze.to_integral_value():
        raise ValueError(f"Kwota {kwota} ma ułamek grosza, a zapis w groszach go nie przyjmuje.")
    return int(grosze)


def z_groszy(grosze: int) -> Decimal:
    return Decimal(grosze).scaleb(-2)


def kwota_tekst(kwota: Decimal) -> str:
    """Kwota do pokazania człowiekowi: zawsze z groszami, bez „zł”, np. `1 000,00`."""
    zaokraglona = kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)
    if zaokraglona.is_zero():
        # Bez tego minus zostałby przed zerem, np. „-0,00”.
        zaokraglona = Decimal("0.00")
    return _z_separatorami(format(zaokraglona, "f"))


def czy_kwota_dziesietna(wartosc: object) -> TypeGuard[Decimal]:
    """Czy wartość to liczba kwotowa `Decimal`. Strona pyta o to tutaj, bo sama nie importuje `decimal`."""
    return isinstance(wartosc, Decimal)


def czy_typ_kwoty_dziesietnej(typ: object) -> bool:
    """Czy adnotacja pola to `Decimal`. Strona czyta typy pól z deklaracji operacji."""
    return typ is Decimal


def wartosc_tekst(wartosc: Decimal, jednostka: Jednostka) -> str:
    """Wartość z jednostką do wzoru i wyniku, np. `1 000,00 zł`, `5,5 %`, `14 dni`."""
    match jednostka:
        case Jednostka.ZL:
            return f"{kwota_tekst(wartosc)} zł"
        case Jednostka.EUR:
            return f"{kwota_tekst(wartosc)} EUR"
        case Jednostka.WALUTA:
            return f"{kwota_tekst(wartosc)} wal."
        case Jednostka.ZL_ZA_EUR:
            return f"{_liczba(wartosc)} zł/EUR"
        case Jednostka.ZL_ZA_WALUTE:
            return f"{_liczba(wartosc)} zł/wal."
        case Jednostka.WALUTA_ZA_EUR:
            return f"{_liczba(wartosc)} wal./EUR"
        case Jednostka.ULAMEK:
            # Stawka jest ułamkiem, a człowiek czyta procenty.
            return f"{_liczba(wartosc * 100)} %"
        case Jednostka.DNI:
            return _z_odmiana(wartosc, ("dzień", "dni", "dni"))
        case Jednostka.MIESIACE:
            return _z_odmiana(wartosc, ("miesiąc", "miesiące", "miesięcy"))
        case Jednostka.LATA:
            return _z_odmiana(wartosc, ("rok", "lata", "lat"))
        case Jednostka.GODZINY:
            return _z_odmiana(wartosc, ("godzina", "godziny", "godzin"))
        case Jednostka.SZTUKI:
            return _z_odmiana(wartosc, ("sztuka", "sztuki", "sztuk"))
        case Jednostka.METRY_KWADRATOWE:
            return f"{_liczba(wartosc)} m²"
        case Jednostka.KILOMETRY:
            return f"{_liczba(wartosc)} km"
        case Jednostka.KILOGRAMY:
            return f"{_liczba(wartosc)} kg"
        case Jednostka.LITRY:
            return f"{_liczba(wartosc)} l"
        case Jednostka.LICZBA:
            return _liczba(wartosc)
        case _:
            assert_never(jednostka)


def zaokraglij(wartosc: Decimal, zaokraglenie: Zaokraglenie) -> Decimal:
    """Zaokrągla według reguły z przepisu.

    Reguły „od połowy” liczą połowę od zera, więc działają tak samo dla kwot ujemnych.
    Reguły „w górę” i „w dół” idą w stronę nazwanego kierunku.
    """
    match zaokraglenie:
        case Zaokraglenie.ZLOTY_OD_50_GR:
            return wartosc.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        case Zaokraglenie.GROSZ_OD_POLOWY:
            return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)
        case Zaokraglenie.GROSZ_W_GORE:
            return wartosc.quantize(_GROSZ, rounding=ROUND_CEILING)
        case Zaokraglenie.GROSZ_W_DOL:
            return wartosc.quantize(_GROSZ, rounding=ROUND_FLOOR)
        case Zaokraglenie.PROCENT_W_GORE:
            # Ułamek 0,1201 to 12,01 %, a przepis zaokrągla procent w górę do pełnego.
            return wartosc.quantize(_GROSZ, rounding=ROUND_CEILING)
        case Zaokraglenie.DZIESIEC_GROSZY_W_DOL:
            # `quantize` zaokrągla do groszy, więc krok 0,10 idzie przez dzielenie.
            krok = Decimal("0.10")
            return (wartosc / krok).to_integral_value(rounding=ROUND_FLOOR) * krok
        case Zaokraglenie.TYSIAC_ZL_OD_POLOWY:
            return (wartosc / 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 1000
        case Zaokraglenie.SETNA_PROCENTA_OD_POLOWY:
            return wartosc.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        case Zaokraglenie.JEDNOSC_OD_POLOWY:
            return wartosc.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        case _:
            assert_never(zaokraglenie)


def _nieprawidlowa(tekst: str) -> Odmowa:
    return Odmowa(
        kod=_KOD_KWOTY,
        komunikat=f"„{tekst}” nie jest poprawną kwotą.",
        co_dalej=_CO_DALEJ_KWOTY,
    )


def _z_separatorami(liczba: str) -> str:
    """Dzieli część całkowitą spacjami po trzy cyfry i zamienia kropkę na przecinek."""
    znak = "-" if liczba.startswith("-") else ""
    calosc, kropka, ulamek = liczba.removeprefix("-").partition(".")
    grupy = f"{int(calosc):,}".replace(",", " ")
    return f"{znak}{grupy}" + (f",{ulamek}" if kropka else "")


def _liczba(wartosc: Decimal) -> str:
    """Liczba bez wymuszonych zer po przecinku, np. `5,5` albo `5 000`."""
    return _z_separatorami(format(wartosc.normalize(), "f"))


def _z_odmiana(wartosc: Decimal, formy: tuple[str, str, str]) -> str:
    if wartosc != wartosc.to_integral_value():
        raise ValueError(f"Liczba {wartosc} nie jest całkowita, a tę jednostkę podaje się w całości.")
    return f"{_liczba(wartosc)} {_forma(abs(int(wartosc)), formy)}"


def _forma(liczba: int, formy: tuple[str, str, str]) -> str:
    """Polska odmiana: 1 dzień, 2 dni, 5 dni. Liczby 12 do 14 zawsze idą w trzecią formę."""
    if liczba == 1:
        return formy[0]
    if liczba % 10 in (2, 3, 4) and liczba % 100 not in (12, 13, 14):
        return formy[1]
    return formy[2]
