"""Wpłaty za miesiąc dla płac: suma wierszy żywych ze znakiem i dzień ostatniej z nich.

Wiersz żywy to wpłata, której nie stornowano. Storno sam jest wierszem zapisu, więc nie wchodzi do sumy osobno.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu, Wplata
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class WplatyMiesiaca:
    wplacono: Decimal
    ostatnia: date | None


def wplaty_miesiaca(k: Kontekst, rodzaj: str, miesiac: Okres) -> WplatyMiesiaca:
    klucz = f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
    wiersze = tuple(
        wiersz for wiersz in rdzen_zapisy.wplaty(k, rodzaj, miesiac.od.year) if wiersz.okres == klucz
    )
    return wplaty_z_wierszy(wiersze)


def wplaty_z_wierszy(wiersze: tuple[Wplata, ...]) -> WplatyMiesiaca:
    stornowane = {wiersz.koryguje_id for wiersz in wiersze if wiersz.rodzaj_zapisu is RodzajZapisu.STORNO}
    zywe = tuple(
        wiersz
        for wiersz in wiersze
        if wiersz.rodzaj_zapisu is not RodzajZapisu.STORNO and wiersz.id not in stornowane
    )
    wplacono = sum((wiersz.kwota for wiersz in zywe), Decimal(0))
    return WplatyMiesiaca(wplacono, max((wiersz.data for wiersz in zywe), default=None))
