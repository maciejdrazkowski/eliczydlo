"""Ekran oznaczeń OSS i IOSS: wybór okresu, lista pozycji i zmiana oznaczenia z potwierdzeniem.

Ekran nic nie liczy. Pola i odmowy idą z operacji `faktury.oss_pozycje` i `faktury.oss_zmien`, a menu „VAT i JPK”
bierze stan z pierwszej z nich.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "faktury.oss_pozycje"


def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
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
    adres="/faktury/oss",
    nazwa="Oznaczenia OSS",
    operacje=(OPERACJA, "faktury.oss_zmien"),
    widok=widok,
    menu=Menu("VAT i JPK", 30),
)
