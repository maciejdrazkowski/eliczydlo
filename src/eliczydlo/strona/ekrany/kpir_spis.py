"""Ekran „Spis z natury” KPiR: formularz operacji `kpir.zapisz_spis` i przycisk przejęcia spisu z 31 grudnia.

Pola bierze się z tej samej operacji, którą wykonuje zapis, więc formularz i zapis nie rozjadą się.
Po odmowie ekran wraca z wartościami, tak jak `kpir_wpis`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "kpir.zapisz_spis"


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
    adres="/ksiega/spis",
    nazwa="Spis z natury",
    # Pierwsza operacja jest główna. Przejęcie spisu z 31 grudnia idzie tym samym ekranem jako drugi przycisk.
    operacje=(OPERACJA, "kpir.przejmij_spis"),
    widok=_widok,
)
