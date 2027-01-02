"""Dodatkowe zobowiązanie nabywcy za fakturę do paragonu bez numeru: wartości z przykładów N001 do N009 i operacja."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.faktury.dane_skutki import DaneSankcji, PoliczSankcje
from eliczydlo.moduly.faktury.operacje_skutki import _zdanie_sankcji
from eliczydlo.moduly.faktury.reguly_skutki import SANKCJA_NABYCA
from eliczydlo.moduly.faktury.usluga_skutki import sankcja_oblicz
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_ZWOLNIONA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)


def _policz(dzien: date, dane: DaneSankcji, cechy: Cechy = JDG) -> Obliczenie:
    return policz(SANKCJA_NABYCA, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _kwota(wynik: Obliczenie) -> Decimal:
    return wynik.kwota("dodatkowe_zobowiazanie").wartosc


# Wartości z przykładów sankcja_nabywcy N001 do N005, N008 z tabeli planu.
@pytest.mark.parametrize(
    ("dzien", "dane", "cechy", "kwota"),
    [
        pytest.param(date(2027, 1, 5), DaneSankcji(True, Decimal("230"), False), JDG, Decimal("230"), id="N001"),
        pytest.param(date(2027, 1, 5), DaneSankcji(True, Decimal("230"), True), JDG, Decimal(0), id="N003"),
        pytest.param(date(2027, 1, 5), DaneSankcji(False, Decimal("230"), False), JDG, Decimal(0), id="N004"),
        pytest.param(date(2026, 2, 1), DaneSankcji(True, Decimal("230"), False), JDG, Decimal("230"), id="N005"),
        pytest.param(
            date(2027, 1, 5), DaneSankcji(True, Decimal("230.55"), False), SPOLKA_CYWILNA, Decimal("230.55"), id="N008"
        ),
    ],
)
def test_dodatkowe_zobowiazanie_z_przykladu(dzien: date, dane: DaneSankcji, cechy: Cechy, kwota: Decimal) -> None:
    assert _kwota(_policz(dzien, dane, cechy)) == kwota


# Odmowy z przykładów N002, N006, N007 i N009: kod i pole formularza.
@pytest.mark.parametrize(
    ("dane", "cechy", "kod", "pole"),
    [
        pytest.param(
            DaneSankcji(True, Decimal("230"), False), JDG_ZWOLNIONA, "faktury.bez_ewidencji_vat", None, id="N002"
        ),
        pytest.param(
            DaneSankcji(True, Decimal("230"), True), SPOLKA_ZOO, "faktury.nie_osoba_fizyczna", "odpowiada_karnie", id="N006"
        ),
        pytest.param(
            DaneSankcji(True, Decimal("230"), True),
            SPOLKA_CYWILNA,
            "faktury.nie_osoba_fizyczna",
            "odpowiada_karnie",
            id="N007",
        ),
        pytest.param(DaneSankcji(True, Decimal(-1), False), JDG, "faktury.kwota_ujemna", "podatek", id="N009"),
    ],
)
def test_odmowa_sankcji_z_kodem_i_polem(dane: DaneSankcji, cechy: Cechy, kod: str, pole: str | None) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(date(2027, 1, 5), dane, cechy)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


# Dzień przed 1.01.2020 nie ma przepisu. Od tego dnia zaczyna się tabela, więc odmowa jest z przepisów.
def test_przed_poczatkiem_przepisu_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(date(2019, 12, 31), DaneSankcji(True, Decimal("230"), False))
    assert blad.value.kod == "przepisy.brak_reguly"


# Operacja liczy to samo co reguła i bierze cechy firmy na dzień ujęcia faktury.
class _FirmaProbna:
    def __init__(self, cechy: Cechy) -> None:
        self._cechy = cechy

    def na_dzien(self, dzien: date) -> Cechy:
        return self._cechy


def _kontekst(cechy: Cechy) -> Kontekst:
    return cast(Kontekst, SimpleNamespace(firma=_FirmaProbna(cechy), przepisy=PRZEPISY))


def test_operacja_sankcja_z_przykladu_n001() -> None:
    polecenie = PoliczSankcje(
        dzien=date(2027, 1, 5), naruszenie=True, podatek=Decimal("230"), odpowiada_karnie=False
    )
    assert _kwota(sankcja_oblicz(_kontekst(JDG), polecenie)) == Decimal("230")


def test_operacja_sankcja_z_przykladu_n006_zwraca_odmowe() -> None:
    polecenie = PoliczSankcje(
        dzien=date(2027, 1, 5), naruszenie=True, podatek=Decimal("230"), odpowiada_karnie=True
    )
    with pytest.raises(Odmowa) as blad:
        sankcja_oblicz(_kontekst(SPOLKA_ZOO), polecenie)
    assert blad.value.kod == "faktury.nie_osoba_fizyczna"


def test_zdanie_mowi_o_zaokragleniu_tylko_przy_kwocie() -> None:
    kwota = _policz(date(2027, 1, 5), DaneSankcji(True, Decimal("230"), False))
    zero = _policz(date(2027, 1, 5), DaneSankcji(False, Decimal("230"), False))
    assert "Urząd może zaokrąglić tę kwotę." in _zdanie_sankcji(kwota)
    assert "Urząd może zaokrąglić" not in _zdanie_sankcji(zero)
