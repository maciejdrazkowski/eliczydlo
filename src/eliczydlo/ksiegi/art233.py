"""Ostrzeżenie z KSH art. 233 § 1 z bilansu spółki.

Gdy bilans wykaże stratę przewyższającą sumę kapitału zapasowego i rezerwowego oraz połowę
kapitału zakładowego, zarząd musi niezwłocznie zwołać zgromadzenie wspólników, które rozstrzyga
o dalszym istnieniu spółki. Program tylko ostrzega: uchwała i zwołanie są decyzją ludzi.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

_ZERO = Decimal("0")

#: Pozycje pasywów bilansu, z których liczy się art. 233 (`ksiegi/zal5` mapowanie).
POZYCJA_KAPITAL_ZAKLADOWY = "A.I"
POZYCJA_KAPITAL_ZAPASOWY = "A.II"
POZYCJA_KAPITAL_REZERWOWY = "A.IV"
POZYCJA_ZYSK_Z_LAT = "A.V"
POZYCJA_WYNIK_NETTO = "A.VI"


def ostrzezenie(
    *,
    kapital_zakladowy: Decimal,
    zapasowy_i_rezerwowe: Decimal,
    zysk_lub_strata: Decimal,
) -> str | None:
    """Tekst ostrzeżenia albo `None`, gdy strata nie przewyższa progu.

    `zysk_lub_strata` to kapitał z lat ubiegłych plus wynik netto z bilansu, z własnym znakiem
    (strata ujemna). Wynik dodatni albo zerowy nie wywołuje ostrzeżenia."""
    if zysk_lub_strata >= _ZERO:
        return None
    strata = -zysk_lub_strata
    prog = zapasowy_i_rezerwowe + kapital_zakladowy / 2
    if strata <= prog:
        return None
    return (
        f"Strata w bilansie ({strata:.2f} zł) przewyższa kapitał zapasowy i rezerwowy "
        f"({zapasowy_i_rezerwowe:.2f} zł) oraz połowę kapitału zakładowego ({prog - zapasowy_i_rezerwowe:.2f} zł). "
        "Zarząd jest obowiązany niezwłocznie zwołać zgromadzenie wspólników w celu powzięcia "
        "uchwały o dalszym istnieniu spółki (KSH art. 233 § 1)."
    )


def z_pasywow(pasywa: Iterable[tuple[str, Decimal]]) -> str | None:
    """Ostrzeżenie z pozycji pasywów bilansu podanych jako `(pozycja, kwota)`.

    Sumuje kwoty po pozycji i podaje progi z A.I, A.II, A.IV, A.V i A.VI. Wszyscy czytający
    bilans (sprawozdanie, dywidenda) idą tą drogą, żeby progi nie rozjechały się między nimi."""
    sumy: dict[str, Decimal] = {}
    for pozycja, kwota in pasywa:
        sumy[pozycja] = sumy.get(pozycja, _ZERO) + kwota
    return ostrzezenie(
        kapital_zakladowy=sumy.get(POZYCJA_KAPITAL_ZAKLADOWY, _ZERO),
        zapasowy_i_rezerwowe=sumy.get(POZYCJA_KAPITAL_ZAPASOWY, _ZERO)
        + sumy.get(POZYCJA_KAPITAL_REZERWOWY, _ZERO),
        zysk_lub_strata=sumy.get(POZYCJA_ZYSK_Z_LAT, _ZERO) + sumy.get(POZYCJA_WYNIK_NETTO, _ZERO),
    )
