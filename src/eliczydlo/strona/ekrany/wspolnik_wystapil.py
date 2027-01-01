"""Ekran wystąpienia wspólnika: formularz `rdzen.wspolnik_wystapil` z polami pozostałych wspólników.

Formularz bierze pola z tej samej operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Wspólny szablon
`operacja.html` pokazuje formularz operacji, a odmowę z zapisu przekłada formularz_z_odmowa tak jak przy innych ekranach.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "rdzen.wspolnik_wystapil"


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
    adres="/firma/wspolnicy/wystapienie",
    nazwa="Wystąpienie wspólnika",
    operacje=(OPERACJA,),
    widok=_widok,
)
