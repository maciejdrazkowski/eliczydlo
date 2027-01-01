"""`Okres.miesiace`: części kalendarzowe przycięte do okresu. Oczekiwane przedziały wpisano ręcznie."""

from datetime import date

from eliczydlo.silnik.okres import Okres


def test_miesiace_przycinaja_pierwszy_i_ostatni_miesiac() -> None:
    assert Okres(date(2026, 1, 15), date(2026, 3, 10)).miesiace() == (
        Okres(date(2026, 1, 15), date(2026, 1, 31)),
        Okres(date(2026, 2, 1), date(2026, 2, 28)),
        Okres(date(2026, 3, 1), date(2026, 3, 10)),
    )


def test_miesiace_roku_przestepnego_maja_29_lutego() -> None:
    miesiace = Okres.rok(2028).miesiace()
    assert len(miesiace) == 12
    assert miesiace[1] == Okres(date(2028, 2, 1), date(2028, 2, 29))


def test_miesiace_przechodza_przez_granice_roku() -> None:
    assert Okres(date(2026, 12, 1), date(2027, 1, 31)).miesiace() == (
        Okres(date(2026, 12, 1), date(2026, 12, 31)),
        Okres(date(2027, 1, 1), date(2027, 1, 31)),
    )


def test_miesiace_jednego_dnia_to_jeden_odcinek() -> None:
    assert Okres(date(2027, 1, 5), date(2027, 1, 5)).miesiace() == (Okres(date(2027, 1, 5), date(2027, 1, 5)),)
