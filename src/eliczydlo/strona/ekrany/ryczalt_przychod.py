"""Ekran „Nowy przychód” w menu Ryczałt: formularz operacji `ryczalt.przychod_dodaj`.

Formularz bierze pola z tej samej operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Odmowę z zapisu
przekłada formularz_z_odmowa, a szablon `operacja.html` jest wspólny z innymi ekranami operacji.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "ryczalt.przychod_dodaj"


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
    adres="/ryczalt/nowy",
    nazwa="Nowy przychód",
    operacje=(OPERACJA,),
    widok=_widok,
    # Pozycja tylko dla firmy, która prowadzi ewidencję ryczałtu. Adres dalej odmawia usługa, a nie menu
    menu=Menu("Ryczałt", 20, widoczne=usluga.ewidencja_dzis),
)
