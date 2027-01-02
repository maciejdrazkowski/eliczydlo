"""Ekran umowy płacowej: formularz `place.umowa_zmien` ze wszystkimi polami warunków.

Pól jest więcej niż osiem, więc ekran ma własny adres. Zapis idzie na operację, a po odmowie widok pokazuje
ten sam formularz z wartościami i komunikatem, jak pozostałe ekrany.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "place.umowa_zmien"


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


EKRAN = Ekran(adres="/place/umowa", nazwa="Umowa płacowa", operacje=(OPERACJA,), widok=widok)
