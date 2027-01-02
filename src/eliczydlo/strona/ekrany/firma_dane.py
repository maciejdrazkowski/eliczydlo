"""Ekran zmiany danych firmy: formularz `rdzen.firma_zmien` z sekcjami Od kiedy, Firma, Kontakt, PKD i Adres.

Formularz bierze pola z tej samej operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Wspólny szablon
`operacja.html` pokazuje formularz, a odmowę z zapisu przekłada `formularz_z_odmowa` tak jak przy innych ekranach.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA_ZMIANY_FIRMY = "rdzen.firma_zmien"


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA_ZMIANY_FIRMY)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN_FIRMA_DANE = Ekran(
    adres="/firma/dane",
    nazwa="Zmień dane firmy",
    operacje=(OPERACJA_ZMIANY_FIRMY,),
    widok=_widok,
)
