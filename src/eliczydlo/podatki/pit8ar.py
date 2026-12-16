"""Wiersz deklaracji PIT-8AR: zryczałtowany podatek od przychodu płatnika (art. 41 ustawy o PIT).

Moduł liczy tylko kwoty jednego wiersza. Stawkę bierze wołający z rejestru reguł, bo
to ona niesie podstawę prawną (np. dla dywidendy stawka z art. 30a ust. 1 pkt 1 ustawy).
Podatek zaokrąglany jest do pełnych złotych (art. 63 § 1 Ordynacji podatkowej).

Wzoru PIT-8AR nie ma w `core/schematy_xsd`, więc ten moduł nie składa XML. Składanie pliku
wymaga wzoru wydanego przez organ (crd.gov.pl); bez niego program nie wystawia PIT-8AR.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import NoReturn

from eliczydlo.bledy import NieprawidloweDaneError

ZLOTO = Decimal("1")


@dataclass(frozen=True)
class WierszPit8ar:
    """Przychód i zryczałtowany podatek za jeden wiersz PIT-8AR, w pełnych złotych."""

    przychod: Decimal
    stawka: Decimal
    podatek: Decimal


def wiersz_pit8ar(przychod: Decimal, stawka: Decimal) -> WierszPit8ar:
    """Wiersz PIT-8AR: podatek = przychód × stawka, zaokrąglony do pełnych złotych.

    Przychód i stawka nieujemne; stawka większa niż 1 to błąd wpisu. Przykład:
    przychód 126,32 zł, stawka 19 %: 126,32 × 0,19 = 24,0008, czyli 24 zł.
    """
    if przychod < 0:
        raise NieprawidloweDaneError(
            "Przychód w wierszu PIT-8AR jest ujemny.", kod="pit8ar.przychod"
        )
    if not Decimal(0) <= stawka <= Decimal(1):
        raise NieprawidloweDaneError(
            "Stawka zryczałtowanego podatku w PIT-8AR musi być z przedziału 0-1.", kod="pit8ar.stawka"
        )
    podatek = (przychod * stawka).quantize(ZLOTO, rounding=ROUND_HALF_UP)
    return WierszPit8ar(przychod=przychod, stawka=stawka, podatek=podatek)


def odmowa_wystawienia(rodzaj: str, rok: int) -> NoReturn:
    """Odmowa wystawienia PIT-8AR albo PIT-8C: program nie ma ich wzoru na ten rok.

    Składanie tych deklaracji wymaga wzoru wydanego przez organ. Gdy go w programie nie ma,
    program nie zgaduje struktury pliku, tylko mówi, gdzie złożyć: w e-Deklaracjach,
    w formularzu interaktywnym."""
    raise NieprawidloweDaneError(
        f"{rodzaj} za {rok} r. nie powstaje w programie: nie ma tu wzoru tej deklaracji na ten rok "
        "i program nie zgaduje jego struktury. Złóż "
        f"{rodzaj} w e-Deklaracjach, w formularzu interaktywnym (podatki.gov.pl, zakładka e-Deklaracje).",
        kod="pit8.odmowa",
    )
