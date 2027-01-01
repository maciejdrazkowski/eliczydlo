"""Odmowa programu: wyjątek dla użytkownika i jego opis jako dane."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.podstawa import Podstawa


def test_opis_odmowy_przenosi_wszystkie_pola() -> None:
    podstawa = Podstawa(eli="DU/2099/1", jednostka="art. 1")
    odmowa = Odmowa(
        kod="test.kod",
        komunikat="Nie policzono.",
        co_dalej="Uzupełnij dane.",
        pole="pozycje.0.stawka",
        przepisy=(podstawa,),
    )
    assert odmowa.opis() == OpisOdmowy(
        kod="test.kod",
        komunikat="Nie policzono.",
        co_dalej="Uzupełnij dane.",
        pole="pozycje.0.stawka",
        przepisy=(podstawa,),
    )
    assert str(odmowa) == "Nie policzono."


def test_odmowa_przechodzi_przez_menedzer_kontekstu_jako_odmowa() -> None:
    # Menedżer kontekstu przypisuje wyjątkowi `__traceback__`. Odmowa musi to znieść i dotrzeć jako Odmowa, a nie TypeError.
    @contextmanager
    def sesja() -> Iterator[None]:
        yield

    with pytest.raises(Odmowa) as blad:
        with sesja():
            raise Odmowa(kod="test.kod", komunikat="Nie policzono.", co_dalej="Uzupełnij.", pole="dzien")
    assert (blad.value.kod, blad.value.komunikat, blad.value.pole) == ("test.kod", "Nie policzono.", "dzien")


def test_z_polem_zmienia_tylko_pole() -> None:
    odmowa = Odmowa(kod="test.kod", komunikat="Nie policzono.", co_dalej="Uzupełnij.", pole=None)
    zmieniona = odmowa.z_polem("dzien_umowy")
    assert (zmieniona.kod, zmieniona.komunikat, zmieniona.co_dalej) == ("test.kod", "Nie policzono.", "Uzupełnij.")
    assert zmieniona.pole == "dzien_umowy"
    assert odmowa.pole is None
