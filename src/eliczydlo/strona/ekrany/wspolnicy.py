"""Ekrany osoby i składu wspólników: formularze `rdzen.osoba_zapisz` i `rdzen.wspolnik_zapisz`.

Formularz bierze pola z tej samej operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Wspólny szablon
`operacja.html` pokazuje formularz operacji, a odmowę z zapisu przekłada formularz_z_odmowa tak jak przy innych ekranach.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA_OSOBY = "rdzen.osoba_zapisz"
OPERACJA_WSPOLNICY = "rdzen.wspolnik_zapisz"


def _widok_operacji(operacja: str) -> Callable[[Kontekst, StanEkranu], WidokEkranu]:
    def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
        # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
        from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
        from eliczydlo.strona.przeklad import formularz_z_odmowa

        op = stan.rejestr.operacja(operacja)
        formularz = formularz_operacji(k, op, stan)
        komunikat = stan.komunikat
        if stan.odmowy:
            formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
        return WidokEkranu(
            szablon="operacja.html",
            dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
        )

    return widok


EKRAN_OSOBY = Ekran(
    adres="/firma/osoby/wpis",
    nazwa="Osoba firmy",
    operacje=(OPERACJA_OSOBY,),
    widok=_widok_operacji(OPERACJA_OSOBY),
)

EKRAN_WSPOLNICY = Ekran(
    adres="/firma/wspolnicy",
    nazwa="Wspólnicy",
    operacje=(OPERACJA_WSPOLNICY,),
    widok=_widok_operacji(OPERACJA_WSPOLNICY),
)
