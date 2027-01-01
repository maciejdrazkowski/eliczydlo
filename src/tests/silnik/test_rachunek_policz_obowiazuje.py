"""`Rachunek.policz` i `Rachunek.obowiazuje`: kontrakt, którego kolejne reguły już używają.

Dziś nie ma wołających poza testami, więc testy pilnują, że działają tak, jak opisuje plan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor
from przepisy_rachunku import PrzepisyRachunku

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.silnik.slad import Obliczenie

OD = date(2026, 1, 1)
WSPOLNIK = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
ZL = Jednostka.ZL


def _wybor[D](regula: Callable[[Rachunek, D], Obliczenie], klucz: str) -> Wybor[D]:
    wiersz = Wiersz(Gdy(), regula, Okno(OD, None))
    return Wybor(klucz=klucz, od=OD, wiersze=(wiersz,), dotyczy=(Podmiot.WSPOLNIK,))


def _wewnetrzna(r: Rachunek, kwota: Decimal) -> Obliczenie:
    # Próg zależy od dnia rachunku: 1000 do 2.11.2026, 3000 od 3.11.2026.
    prog = r.przepis("test.prog")
    return r.wynik(r.suma("suma", "Suma", r.dana("kwota", "Kwota", kwota, ZL), prog))


_WEWNETRZNA = _wybor(_wewnetrzna, "test.wewnetrzna")


def _zewnetrzna(r: Rachunek, dane: tuple[Decimal, date | None]) -> Obliczenie:
    kwota, dzien = dane
    wewnetrzna = r.policz(_WEWNETRZNA, kwota, na_dzien=dzien)
    return r.wynik(r.z_obliczenia("z_wewnetrznej", "Wynik wewnętrznego liczenia", wewnetrzna, "suma"))


_ZEWNETRZNA = _wybor(_zewnetrzna, "test.zewnetrzna")


@pytest.mark.parametrize(
    ("dzien", "oczekiwana"),
    [(None, Decimal("3005")), (date(2026, 11, 2), Decimal("1005"))],
)
def test_policz_zagniezdzone_bierze_dzien_z_rachunku_albo_z_argumentu(
    dzien: date | None, oczekiwana: Decimal
) -> None:
    obliczenie = policz(
        _ZEWNETRZNA, (Decimal("5"), dzien), cechy=WSPOLNIK, na_dzien=date(2026, 11, 3), przepisy=PrzepisyRachunku()
    )
    assert obliczenie.kwota("z_wewnetrznej").wartosc == oczekiwana


def test_obowiazuje_zapisuje_ustalenie_dla_dnia_rachunku() -> None:
    r = Rachunek(WSPOLNIK, date(2026, 3, 1), PrzepisyRachunku(), "test:obowiazuje", policz)

    assert r.obowiazuje("test.ulga") is True

    ustalenie = r.ustalenia[0]
    assert (ustalenie.klucz, ustalenie.wartosc, ustalenie.opis) == ("test.ulga", True, "Przepis obowiązuje.")


def test_obowiazuje_po_ostatnim_oknie_to_falsz_zapisany_pod_jako() -> None:
    r = Rachunek(WSPOLNIK, date(2027, 1, 1), PrzepisyRachunku(), "test:obowiazuje", policz)

    assert r.obowiazuje("test.ulga", jako="ulga_2027") is False

    ustalenie = r.ustalenia[0]
    assert (ustalenie.klucz, ustalenie.wartosc, ustalenie.opis) == ("ulga_2027", False, "Przepis nie obowiązuje.")


def test_drugi_odczyt_obowiazuje_bez_jako_to_blad() -> None:
    r = Rachunek(WSPOLNIK, date(2026, 3, 1), PrzepisyRachunku(), "test:obowiazuje", policz)
    r.obowiazuje("test.ulga")

    with pytest.raises(ValueError, match="test.ulga"):
        r.obowiazuje("test.ulga")
