"""Warianty: odmowa środkowego nie zatrzymuje pozostałych, dwa warianty o tych samych cechach liczą swoje dane."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.warianty import Wariant, WynikWariantu, policz_warianty
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor
from przepisy_rachunku import PrzepisyRachunku

ZL = Jednostka.ZL
OKNO_TESTU = Okno(date(2027, 1, 1), None)
DZIEN = date(2027, 1, 31)
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PROG = Decimal("120000")


def _skala(r: Rachunek, podstawa_wartosc: Decimal) -> Obliczenie:
    # Skala testowa: 12 % minus 3600 zł do 120 000 zł, dalej 10 800 zł plus 32 % nadwyżki.
    podstawa = r.dana("podstawa", "Podstawa opodatkowania", podstawa_wartosc, ZL)
    prog = r.dana("prog", "Próg pierwszego wiersza", PROG, ZL)
    if r.porownaj("wiersz", "Podstawa w pierwszym wierszu", podstawa, Relacja.NIE_WIEKSZE, prog):
        surowy = r.iloczyn(
            "surowy", "Podatek przed kwotą zmniejszającą", podstawa,
            r.dana("stawka_pierwsza", "Stawka pierwszego wiersza", Decimal("0.12"), Jednostka.ULAMEK),
        )
        podatek = r.roznica(
            "podatek", "Podatek", surowy, r.dana("zmniejszenie", "Kwota zmniejszająca", Decimal("3600"), ZL),
        )
    else:
        nadwyzka = r.roznica("nadwyzka", "Nadwyżka ponad próg", podstawa, prog)
        czesc = r.iloczyn(
            "czesc", "Podatek od nadwyżki", nadwyzka,
            r.dana("stawka_druga", "Stawka drugiego wiersza", Decimal("0.32"), Jednostka.ULAMEK),
        )
        podatek = r.suma(
            "podatek", "Podatek", r.dana("kwota_stala", "Kwota stała", Decimal("10800"), ZL), czesc,
        )
    return r.wynik(podatek)


_WYBOR: Wybor[Decimal] = Wybor(klucz="test.skala", od=date(2027, 1, 1), wiersze=(Wiersz(Gdy(), _skala, OKNO_TESTU),))


def _podstawa(kod: str) -> Decimal:
    match kod:
        case "a":
            return Decimal("120000")
        case "b":
            return Decimal("150000")
        case _:
            raise ValueError(f"Brak danych testowych dla wariantu {kod}.")


def _licz_skale(wariant: Wariant) -> Obliczenie:
    return policz(
        _WYBOR, _podstawa(wariant.kod), cechy=wariant.cechy, na_dzien=DZIEN, przepisy=PrzepisyRachunku(),
    )


def _licz_srodkowy_odmawia(wariant: Wariant) -> Obliczenie:
    if wariant.kod == "srodkowy":
        raise Odmowa(
            "test.srodkowy", "Wariant środkowy nie dotyczy tej sprawy.", "Wybierz wariant pierwszy albo trzeci.",
        )
    return policz(
        _WYBOR, Decimal("120000"), cechy=wariant.cechy, na_dzien=DZIEN, przepisy=PrzepisyRachunku(),
    )


def test_srodkowa_odmowa_nie_przerywa_pozostalych_wariantow() -> None:
    warianty = (
        Wariant("pierwszy", "Pierwszy", JDG_KPIR),
        Wariant("srodkowy", "Środkowy", JDG_KPIR),
        Wariant("trzeci", "Trzeci", JDG_KPIR),
    )

    wyniki = policz_warianty(_licz_srodkowy_odmawia, warianty)

    assert len(wyniki) == 3
    assert [wynik.wariant for wynik in wyniki] == list(warianty)

    assert wyniki[0].odmowa is None
    assert wyniki[0].obliczenie is not None
    assert wyniki[0].obliczenie.ustalenie("wiersz").wartosc is True

    assert wyniki[1].obliczenie is None
    assert wyniki[1].odmowa == OpisOdmowy(
        kod="test.srodkowy",
        komunikat="Wariant środkowy nie dotyczy tej sprawy.",
        co_dalej="Wybierz wariant pierwszy albo trzeci.",
        pole=None,
        przepisy=(),
    )

    assert wyniki[2].odmowa is None
    assert wyniki[2].obliczenie is not None
    assert wyniki[2].obliczenie.ustalenie("wiersz").wartosc is True


def test_dwa_warianty_o_rownych_cechach_licza_dane_wybrane_po_kodzie() -> None:
    wariant_a = Wariant("a", "Wariant A", JDG_KPIR)
    wariant_b = Wariant("b", "Wariant B", JDG_KPIR)
    assert wariant_a.cechy == wariant_b.cechy

    wyniki = policz_warianty(_licz_skale, (wariant_a, wariant_b))

    assert wyniki[0].wariant == wariant_a
    assert wyniki[0].odmowa is None
    assert wyniki[0].obliczenie is not None
    assert wyniki[0].obliczenie.kwota("podstawa").wartosc == Decimal("120000")
    assert wyniki[0].obliczenie.kwota("podatek").wartosc == Decimal("10800")

    assert wyniki[1].wariant == wariant_b
    assert wyniki[1].odmowa is None
    assert wyniki[1].obliczenie is not None
    assert wyniki[1].obliczenie.kwota("podstawa").wartosc == Decimal("150000")
    assert wyniki[1].obliczenie.kwota("podatek").wartosc == Decimal("20400")


def test_wyjatek_inny_niz_odmowa_przechodzi_dalej() -> None:
    def _licz(wariant: Wariant) -> Obliczenie:
        if wariant.kod == "b":
            raise ValueError("Błąd programu w wariancie b.")
        return _licz_skale(wariant)

    with pytest.raises(ValueError, match="Błąd programu w wariancie b."):
        policz_warianty(_licz, (Wariant("a", "Wariant A", JDG_KPIR), Wariant("b", "Wariant B", JDG_KPIR)))


def test_wynik_wariantu_ma_dokladnie_jedno_z_obliczenia_i_odmowy() -> None:
    wariant = Wariant("a", "Wariant A", JDG_KPIR)
    obliczenie = _licz_skale(wariant)
    odmowa = OpisOdmowy(kod="test.kod", komunikat="Nie.", co_dalej="Zmień dane.", pole=None, przepisy=())

    with pytest.raises(ValueError):
        WynikWariantu(wariant, None, None)
    with pytest.raises(ValueError):
        WynikWariantu(wariant, obliczenie, odmowa)
    assert WynikWariantu(wariant, obliczenie, None).odmowa is None
