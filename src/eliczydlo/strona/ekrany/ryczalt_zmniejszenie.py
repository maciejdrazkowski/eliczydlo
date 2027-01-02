"""Ekran „Zmniejsz przychód” w ewidencji ryczałtu: formularz operacji `ryczalt.przychod_zmniejsz`.

Otwiera się z wiersza ewidencji z parametrem `wpis_id`. Formularz dostaje po jednym wierszu pozycji na każdy czynny
wpis z tym samym numerem dowodu, a wiersz bez kwoty do zapisu nie trafia.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane_poprawki import WskazanyWpis
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "ryczalt.przychod_zmniejsz"


def _opis_wpisu(wpis: WskazanyWpis) -> str:
    return f"{wpis.data_uzyskania:%d.%m.%Y}, dowód {wpis.numer_dowodu}, {kwota_tekst(wpis.kwota)} zł, stawka {wpis.stawka}."


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    parametry = dict(stan.parametry)
    wpisy = usluga.wpisy_dowodu(k, int(parametry["wpis_id"])) if "wpis_id" in parametry else ()
    wartosci = dict(stan.wartosci)
    # Wiersz pozycji powstaje z klucza `pozycje.N.*`, więc każdy wpis dostaje swój wiersz z ukrytym numerem
    for n, wpis in enumerate(wpisy):
        wartosci.setdefault(f"pozycje.{n}.wpis_id", str(wpis.id))
    formularz = formularz_operacji(k, op, dataclasses.replace(stan, wartosci=tuple(wartosci.items())))
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    zdanie = " ".join(_opis_wpisu(wpis) for wpis in wpisy)
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=zdanie, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(
    adres="/ryczalt/zmniejsz",
    nazwa="Zmniejsz przychód",
    operacje=(OPERACJA,),
    widok=_widok,
    # Pozycja tylko dla firmy, która prowadzi ewidencję ryczałtu. Adres dalej odmawia usługa, a nie menu
    menu=Menu("Ryczałt", 30, widoczne=usluga.ewidencja_dzis),
)
