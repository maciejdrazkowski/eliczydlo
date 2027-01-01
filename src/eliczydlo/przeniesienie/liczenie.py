"""Zmiany w liczeniu, które raport przeniesienia pokazuje przed zgodą.

Moduł podaje `KontrolaLiczenia`, a budowa zbiera z niej `ZmianaLiczenia` tylko dla cech firmy.
Zamkniętych okresów wyniki nie zmieniają, więc pokazuje się w nich tylko kwotę z pierwszego otwartego okresu.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class WynikOkresu:
    """Wynik jednego okresu: wartość zapisana w starym programie i policzona przez nowy.

    `odmowa` to kod odmowy, gdy okresu nie dało się policzyć. Brak wartości nie jest zerem,
    więc `zapisana` i `policzona` mogą być `None`.
    """

    okres: Okres
    zapisana: Decimal | None
    policzona: Decimal | None
    odmowa: str | None
    skutek_w_otwartym: Decimal | None


@dataclass(frozen=True, slots=True)
class KontrolaLiczenia:
    pole: str
    funkcja: Callable[[Kontekst], tuple[WynikOkresu, ...]]


@dataclass(frozen=True, slots=True)
class ZmianaLiczenia:
    """Wyniki jednej kontroli modułu, już przefiltrowane do okresów pasujących do cech firmy."""

    modul: str
    pole: str
    wyniki: tuple[WynikOkresu, ...]
