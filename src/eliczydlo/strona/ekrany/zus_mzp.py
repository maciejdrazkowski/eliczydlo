"""Ekran ręczny Małego ZUS Plus: podstawa za rok z listą części roku poprzedniego.

Lista części nie mieści się w deklaracji ekranu, więc ekran nie jest wzorcowy. Formularz bierze pola z operacji
`zus.mzp_ustal`, a zapis idzie tą samą trasą co CLI. Ekran niczego nie liczy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA_MZP = "zus.mzp_ustal"


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA_MZP)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(
    adres="/zus/maly-zus-plus",
    nazwa="Mały ZUS Plus",
    operacje=(OPERACJA_MZP,),
    widok=_widok,
)
