"""Przykłady operacji ewidencji VAT dla wspólnego testu wejść: wycofanie wpisu.

Dane są fikcyjne. Wycofanie wpisu, którego nie ma w ewidencji, odmawia przed jakimkolwiek zapisem, więc przykład nie
potrzebuje wierszy wstępnych.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Brak wpisu o takim numerze to stan, który przykład zostawia firmie bez zmian."""


PRZYKLADY_WPIS: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.wpis_wycofaj",
        opis="Wycofanie wpisu o numerze 999, którego nie ma w ewidencji: odmowa, nic nie zostaje wycofane.",
        przygotuj=_bez_stanu,
        teksty=(("wpis_id", "999"), ("powod", "Pomyłka w dowodzie")),
        wynik=None,
        kod_odmowy="vat.wpis_nie_istnieje",
    ),
)
