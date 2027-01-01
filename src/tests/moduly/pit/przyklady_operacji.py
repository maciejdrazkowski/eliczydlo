"""Przykłady operacji PIT dla wspólnego testu wejść: zapis odpowiedzi o rozliczeniu kosztów w KPiR.

Zapis nie odmawia w firmie na KPiR, bo dostępność tej operacji wymaga tej księgi. Przykłady wpisują dwie odpowiedzi
za rok 2026, a wynik to rok zapisu. Sprawdzenie odpowiedzi i zastępowania zapisu jest w `test_usluga_koszt.py`.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis odpowiedzi tworzy wpis sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="pit.rozliczenie_kosztow_zapisz",
        opis="KPiR, firma stale rozdziela koszty na lata: odpowiedź za 2026 rok zostaje zapisana.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("memorialowe", "tak")),
        wynik=2026,
    ),
    PrzykladOperacji(
        klucz="pit.rozliczenie_kosztow_zapisz",
        opis="KPiR, koszty bez rozdzielania na lata: odpowiedź za 2026 rok zostaje zapisana.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("memorialowe", "nie")),
        wynik=2026,
    ),
)
