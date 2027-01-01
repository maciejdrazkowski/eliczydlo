"""Cechy firmy dla rozliczeń VAT: cechy ostatniej części okresu, w której firma jest czynnym podatnikiem."""

from __future__ import annotations

from eliczydlo.silnik.firma import Cechy, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres


def cechy_czynnej(k: Kontekst, okres: Okres) -> Cechy:
    # Okres dzielimy według zmian cech firmy, a cechy bierzemy z ostatniej części, w której firma była czynna.
    czesci = sorted(k.firma.podziel(okres), key=lambda czesc: czesc.okno.od)
    for czesc in reversed(czesci):
        if czesc.cechy.vat is StatusVat.CZYNNY:
            return czesc.cechy
    raise Odmowa(
        "vat.tylko_czynny",
        "Ta czynność dotyczy tylko czynnego podatnika VAT.",
        "Sprawdź status VAT firmy na ten dzień.",
    )
