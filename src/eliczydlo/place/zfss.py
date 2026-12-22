"""Odpis na Zakładowy Fundusz Świadczeń Socjalnych: ustawa o ZFŚS.

Fundusz tworzy się z corocznego odpisu podstawowego (art. 5 ust. 1), gdy pracodawca zatrudnia
co najmniej 50 pracowników w przeliczeniu na pełne etaty na 1 stycznia (art. 3 ust. 1). Poniżej
tego progu fundusz istnieje tylko na wniosek pracodawcy, a wtedy liczy się tak samo.

Odpis to 37,5 % przeciętnego wynagrodzenia miesięcznego w gospodarce narodowej z roku poprzedniego
albo z drugiego półrocza roku poprzedniego, gdy wyższe (art. 5 ust. 2), razy przeciętna liczba
zatrudnionych w etatach. Co najmniej 75 % przekazuje się do 31 maja, całość do 30 września (art. 6 ust. 2).

Moduł nie czyta bazy. Dostaje etaty od wołającego i wartości z rejestru. Brak obwieszczenia GUS
za rok poprzedni to wyjątek `PodatkiError`, nie zero: fundusz z zerowym odpisem byłby zmyślony."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul

_GROSZ = Decimal("0.01")
#: Od tej liczby etatów na 1 stycznia fundusz można utworzyć na wniosek zakładowej organizacji związkowej
#: (art. 3 ust. 1c ustawy o ZFŚS). Wtedy terminy rat z art. 6 ust. 2 wiążą tak jak przy funduszu obowiązkowym.
_PROG_NA_WNIOSEK_ZWIAZKU = Decimal("20")
_ZASTRZEZENIE_ZWIAZEK = (
    "Fundusz na wniosek pracodawcy przy 20 i więcej etatach może powstać też na wniosek zakładowej organizacji "
    "związkowej (art. 3 ust. 1c). Wtedy terminy z art. 6 ust. 2 wiążą. Program nie zapisuje, kto złożył wniosek, "
    "więc terminów nie pokazuje: sprawdź, czy związek złożył wniosek."
)


@dataclass(frozen=True)
class Odpis:
    """Odpis za rok. `kwota` to całość odpisu; `pierwsza_rata` to co najmniej 75 % do 31 maja,
    `druga_rata` to reszta, którą trzeba przekazać do 30 września. Gdy odpisu nie ma, `kwota` jest zero
    i `powod_braku` mówi dlaczego (brak obowiązku i brak wyboru)."""

    rok: int
    obowiazek: bool
    etaty_przecietne: Decimal
    podstawa: Decimal | None
    kwota: Decimal
    pierwsza_rata: Decimal
    druga_rata: Decimal
    powod_braku: str
    #: Czy raty z art. 6 ust. 2 są obowiązkiem. Fundusz z mocy prawa tak; fundusz na wniosek pracodawcy poniżej
    #: 50 etatów nie (art. 6 ust. 2a), więc raty wtedy są tylko podziałem informacyjnym i nie tworzą pozycji terminowych.
    terminy_ustawowe: bool
    #: Zastrzeżenie, gdy program nie wie, czy terminy wiążą (art. 3 ust. 1c). Pusty, gdy wiedza jest pełna.
    zastrzezenie: str


def obowiazek(etaty_na_1_stycznia: Decimal, *, dzien: date) -> bool:
    """Czy fundusz jest obowiązkowy: co najmniej próg etatów z art. 3 ust. 1 na 1 stycznia."""
    prog = rejestr_regul.wartosc(rejestr_regul.ZFSS_PROG_ETATOW, dzien)
    return etaty_na_1_stycznia >= prog


def podstawa_odpisu(rok: int) -> Decimal:
    """Wyższa z dwóch podstaw z art. 5 ust. 2 dla odpisu za `rok`: przeciętne wynagrodzenie roku
    poprzedniego i drugiego półrocza roku poprzedniego. Oba czyta się na 1 stycznia odpisu,
    bo obwieszczenia obowiązują przez cały rok, który one obsługują."""
    dzien = date(rok, 1, 1)
    rok_poprzedni = rejestr_regul.wartosc(rejestr_regul.ZFSS_PRZECIETNE_ROK, dzien)
    polrocze = rejestr_regul.wartosc(rejestr_regul.ZFSS_PRZECIETNE_II_POLROCZE, dzien)
    return max(rok_poprzedni, polrocze)


def bez_odpisu(rok: int, etaty_przecietne: Decimal, powod: str) -> Odpis:
    """Odpis zerowy z powodem: zestawienie nie zostawia kwoty zero bez wyjaśnienia."""
    zero = Decimal("0.00")
    return Odpis(
        rok=rok,
        obowiazek=False,
        etaty_przecietne=etaty_przecietne,
        podstawa=None,
        kwota=zero,
        pierwsza_rata=zero,
        druga_rata=zero,
        powod_braku=powod,
        terminy_ustawowe=False,
        zastrzezenie="",
    )


def odpis(
    *,
    rok: int,
    etaty_przecietne: Decimal,
    etaty_na_1_stycznia: Decimal,
    obowiazkowy: bool,
    dobrowolny: bool,
) -> Odpis:
    """Odpis za `rok` przy przeciętnej liczbie etatów `etaty_przecietne`. Bez obowiązku i bez
    wyboru pracodawcy odpisu nie ma i nie ma też wyliczenia podstawy (nie ma czego zgadywać).
    `etaty_na_1_stycznia` decyduje o progu art. 3 ust. 1c; terminy rat wiążą tylko fundusz obowiązkowy."""
    if not obowiazkowy and not dobrowolny:
        return bez_odpisu(
            rok,
            etaty_przecietne,
            "poniżej progu etatów i bez wyboru Funduszu na wniosek pracodawcy (art. 3 ust. 1)",
        )
    procent = rejestr_regul.wartosc(rejestr_regul.ZFSS_PROCENT_ODPISU, date(rok, 1, 1))
    procent_raty = rejestr_regul.wartosc(rejestr_regul.ZFSS_PROCENT_PIERWSZEJ_RATY, date(rok, 1, 1))
    podstawa = podstawa_odpisu(rok)
    kwota = (podstawa * procent * etaty_przecietne).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    if kwota == 0:
        return bez_odpisu(rok, etaty_przecietne, "przeciętna liczba etatów wynosi zero, odpis nie powstaje")
    # Pierwsza rata zaokrąglana w górę do grosza: art. 6 ust. 2 wymaga co najmniej 75 % do 31 maja, więc ułamek
    # grosza nie może zejść poniżej minimum. Druga rata to reszta, więc obie sumują się do kwoty odpisu.
    pierwsza = (kwota * procent_raty).quantize(_GROSZ, rounding=ROUND_CEILING)
    zwiazek = not obowiazkowy and etaty_na_1_stycznia >= _PROG_NA_WNIOSEK_ZWIAZKU
    return Odpis(
        rok=rok,
        obowiazek=obowiazkowy,
        etaty_przecietne=etaty_przecietne,
        podstawa=podstawa,
        kwota=kwota,
        pierwsza_rata=pierwsza,
        druga_rata=kwota - pierwsza,
        powod_braku="",
        terminy_ustawowe=obowiazkowy,
        zastrzezenie=_ZASTRZEZENIE_ZWIAZEK if zwiazek else "",
    )
