"""Odmowa programu: wyjątek dla użytkownika i jego opis jako dane."""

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


def test_z_polem_zmienia_tylko_pole() -> None:
    odmowa = Odmowa(kod="test.kod", komunikat="Nie policzono.", co_dalej="Uzupełnij.", pole=None)
    zmieniona = odmowa.z_polem("dzien_umowy")
    assert (zmieniona.kod, zmieniona.komunikat, zmieniona.co_dalej) == ("test.kod", "Nie policzono.", "Uzupełnij.")
    assert zmieniona.pole == "dzien_umowy"
    assert odmowa.pole is None
