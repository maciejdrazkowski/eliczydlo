"""Ekran wpisu podatku lokalnego: formularz zapisu albo poprawy z tabelą rat.

Pola i ich kolejność daje operacja, więc ekran niczego nie liczy. Raty są polem `raty` formularza operacji,
a szablon jest ogólny `operacja.html`, bo tabela rat mieści się w jego polach.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA_ZAPISU = "rdzen.podatek_lokalny_zapisz"
OPERACJA_POPRAWY = "rdzen.podatek_lokalny_popraw"


def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    # Z listy wpisów ekran otwiera się w poprawie, a z przycisku „Dodaj” w zapisie.
    operacja = OPERACJA_POPRAWY if dict(stan.parametry).get("operacja") == OPERACJA_POPRAWY else OPERACJA_ZAPISU
    op = stan.rejestr.operacja(operacja)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(
    adres="/podatki/lokalne/wpis",
    nazwa="Podatek lokalny",
    operacje=(OPERACJA_ZAPISU, OPERACJA_POPRAWY),
    widok=widok,
)
