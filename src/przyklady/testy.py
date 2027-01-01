"""Testy przykładów jednego modułu dla pytest: po jednej funkcji na rodzaj kontroli.

Plik testów modułu przypisuje wynik do nazw `test_*`, a pytest zbiera je z przestrzeni nazw.
"""

from collections.abc import Callable

from eliczydlo.przepisy import zbior
from przyklady.kontrola import braki_pokrycia, braki_wrazliwosci, wybory_modulu
from przyklady.uruchom import sprawdz


def testy_modulu(modul: str) -> tuple[Callable[[], None], Callable[[], None], Callable[[], None]]:
    """Zwraca `(test_przyklad, test_pokrycie, test_wrazliwosc)` dla modułu `modul`."""

    def test_przyklad() -> None:
        przepisy = zbior.wczytaj()
        for wybor, _, przyklady in wybory_modulu(modul):
            for p in przyklady:
                bledy = sprawdz(p, wybor, przepisy)
                assert bledy == (), f"{p.id}: {bledy}"

    def test_pokrycie() -> None:
        przepisy = zbior.wczytaj()
        for wybor, opis, przyklady in wybory_modulu(modul):
            braki = braki_pokrycia(wybor, opis, przyklady, przepisy)
            assert braki == (), braki

    def test_wrazliwosc() -> None:
        przepisy = zbior.wczytaj()
        for wybor, _, przyklady in wybory_modulu(modul):
            braki = braki_wrazliwosci(wybor, przyklady, przepisy)
            assert braki == (), braki

    return test_przyklad, test_pokrycie, test_wrazliwosc
