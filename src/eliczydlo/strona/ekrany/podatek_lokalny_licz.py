"""Ekran liczenia podatku lokalnego za rok: formularz z pozycjami i wynik bez zapisu.

Formularz bierze pola z operacji `rdzen.podatek_lokalny_policz`, więc ekran niczego nie liczy i nie ma własnej listy pól.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "rdzen.podatek_lokalny_policz"


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(
    adres="/podatki/lokalne/licz",
    nazwa="Licz podatek lokalny",
    operacje=(OPERACJA,),
    widok=_widok,
    menu=Menu("Podatki", 72),
)
