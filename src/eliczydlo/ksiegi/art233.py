"""Ostrzeżenie z KSH art. 233 § 1 z bilansu spółki.

Gdy bilans wykaże stratę przewyższającą sumę kapitału zapasowego i rezerwowego oraz połowę
kapitału zakładowego, zarząd musi niezwłocznie zwołać zgromadzenie wspólników, które rozstrzyga
o dalszym istnieniu spółki. Program tylko ostrzega: uchwała i zwołanie są decyzją ludzi.
"""

from __future__ import annotations

from decimal import Decimal

_ZERO = Decimal("0")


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
