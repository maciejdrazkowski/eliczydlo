"""Kara za fakturę poza KSeF: wartości z przykładów 001 do 012 i granica dnia wejścia przepisu, z prawdziwych przepisów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_skutki import DaneKary, Naruszenie, PoliczKare
from eliczydlo.moduly.faktury.reguly_skutki import KARA_KSEF
from eliczydlo.moduly.faktury.usluga_skutki import kara_oblicz
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def _policz(dzien: date, dane: DaneKary, cechy: Cechy = JDG) -> Obliczenie:
    return policz(KARA_KSEF, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _granica(wynik: Obliczenie) -> Decimal:
    return wynik.kwota("gorna_granica").wartosc


def _bez_karnego(wynik: Obliczenie) -> bool:
    wartosc = wynik.ustalenie("bez_postepowania_karnego").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


# Dzień przed 1.01.2028 daje zero, a pierwszy dzień obowiązywania daje pełną karę.
@pytest.mark.parametrize(
    ("dzien", "granica"),
    [
        pytest.param(date(2027, 12, 31), Decimal(0), id="przed_wejsciem"),
        pytest.param(date(2028, 1, 1), Decimal("230"), id="pierwszy_dzien"),
    ],
)
def test_granica_kary_na_dzien_wejscia_przepisu(dzien: date, granica: Decimal) -> None:
    dane = DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("230"), Decimal("1230"), None)
    assert _granica(_policz(dzien, dane)) == granica


# Wartości z przykładów kara_ksef 001 do 007, 009 i 010 z tabeli planu.
@pytest.mark.parametrize(
    ("dzien", "dane", "granica", "bez_karnego", "termin"),
    [
        pytest.param(
            date(2027, 12, 31),
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("230"), Decimal("1230"), None),
            Decimal(0), True, None, id="001",
        ),
        pytest.param(
            date(2028, 1, 1),
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("230"), Decimal("1230"), None),
            Decimal("230"), True, None, id="002",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal(0), Decimal("1000"), None),
            Decimal("187"), True, None, id="003",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("0.01"), Decimal("1000"), None),
            Decimal("0.01"), True, None, id="004",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(Naruszenie.NIEZGODNIE_ZE_WZOREM, SposobWystawienia.AWARIA, Decimal("230"), Decimal("1230"), None),
            Decimal("230"), False, None, id="005",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(Naruszenie.NIEZGODNIE_ZE_WZOREM, SposobWystawienia.AWARIA_CALKOWITA, Decimal("230"), Decimal("1230"), None),
            Decimal(0), False, None, id="006",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(
                Naruszenie.NIE_PRZESLANO_W_TERMINIE,
                SposobWystawienia.OFFLINE24,
                Decimal("230"),
                Decimal("1230"),
                date(2028, 1, 8),
            ),
            Decimal("230"), True, date(2028, 1, 24), id="007",
        ),
        pytest.param(
            date(2026, 2, 1),
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("230"), Decimal("1230"), None),
            Decimal(0), True, None, id="009",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(
                Naruszenie.NIE_PRZESLANO_W_TERMINIE,
                SposobWystawienia.AWARIA_CALKOWITA,
                Decimal("230"),
                Decimal("1230"),
                None,
            ),
            Decimal(0), False, None, id="010",
        ),
        pytest.param(
            date(2028, 1, 3),
            DaneKary(
                Naruszenie.NIE_WYSTAWIONO_W_KSEF,
                SposobWystawienia.AWARIA_CALKOWITA,
                Decimal("230"),
                Decimal("1230"),
                None,
            ),
            Decimal(0), False, None, id="awaria_calkowita_bez_wystawienia",
        ),
    ],
)
def test_kara_z_przykladu(
    dzien: date, dane: DaneKary, granica: Decimal, bez_karnego: bool, termin: date | None
) -> None:
    wynik = _policz(dzien, dane)
    assert _granica(wynik) == granica
    assert _bez_karnego(wynik) is bez_karnego
    zaplata = wynik.termin("faktury.zaplata_kary")
    if termin is None:
        assert zaplata is None
    else:
        assert zaplata is not None
        assert zaplata.dzien == termin


# Kara jest niepodatkową należnością budżetu państwa, więc termin z soboty i dnia wolnego przechodzi na dzień roboczy.
@pytest.mark.parametrize(
    ("doreczono", "ustawowy", "dzien"),
    [
        pytest.param(date(2028, 1, 8), date(2028, 1, 22), date(2028, 1, 24), id="sobota_na_poniedzialek"),
        pytest.param(date(2028, 1, 7), date(2028, 1, 21), date(2028, 1, 21), id="piatek_bez_przesuniecia"),
    ],
)
def test_zaplata_kary_przesuwa_termin_na_dzien_roboczy(doreczono: date, ustawowy: date, dzien: date) -> None:
    dane = DaneKary(
        Naruszenie.NIE_PRZESLANO_W_TERMINIE, SposobWystawienia.OFFLINE24, Decimal("230"), Decimal("1230"), doreczono
    )
    zaplata = _policz(date(2028, 1, 3), dane).termin("faktury.zaplata_kary")
    assert zaplata is not None
    assert zaplata.dzien_ustawowy == ustawowy
    assert zaplata.dzien == dzien


# Zero przy awarii całkowitej wynika z nowelizacji, która wykreśliła ją z art. 106ni ust. 1 pkt 2, a nie z art. 106nf ust. 7.
def test_zero_przy_awarii_calkowitej_ma_podstawe_z_nowelizacji() -> None:
    dane = DaneKary(Naruszenie.NIEZGODNIE_ZE_WZOREM, SposobWystawienia.AWARIA_CALKOWITA, Decimal("230"), Decimal("1230"), None)
    wynik = _policz(date(2028, 1, 3), dane)
    podstawy = [(podstawa.eli, podstawa.jednostka) for podstawa in wynik.kwota("gorna_granica").przepisy]
    assert ("DU/2026/1745", "art. 2 pkt 1") in podstawy
    assert ("DU/2004/535", "art. 106nf ust. 7") not in podstawy


# Odmowy z przykładów 008, 011 i 012: kod i pole formularza.
@pytest.mark.parametrize(
    ("dane", "kod", "pole"),
    [
        pytest.param(
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal(-1), Decimal("1230"), None),
            "faktury.kwota_ujemna", "podatek", id="008",
        ),
        pytest.param(
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.OFFLINE24, Decimal("230"), Decimal("1230"), None),
            "faktury.naruszenie_niezgodne", "sposob", id="011",
        ),
        pytest.param(
            DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("230"), Decimal(-1), None),
            "faktury.kwota_ujemna", "naleznosc", id="012",
        ),
    ],
)
def test_odmowa_kary_z_kodem_i_polem(dane: DaneKary, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(date(2028, 1, 3), dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


# Status VAT nie zmienia kary, bo tabela kary nie zależy od cech firmy.
def test_kara_nie_zalezy_od_statusu_vat() -> None:
    dane = DaneKary(Naruszenie.NIE_WYSTAWIONO_W_KSEF, SposobWystawienia.POZA_KSEF, Decimal("230"), Decimal("1230"), None)
    assert _granica(_policz(date(2028, 1, 1), dane, ZWOLNIONA)) == Decimal("230")


# Operacja liczy to samo co reguła i nie zapisuje niczego, więc wystarczy kontekst z firmą i przepisami.
class _FirmaProbna:
    def na_dzien(self, dzien: date) -> Cechy:
        return JDG


def _kontekst() -> Kontekst:
    return cast(Kontekst, SimpleNamespace(firma=_FirmaProbna(), przepisy=PRZEPISY))


def test_operacja_kara_z_przykladu_002() -> None:
    polecenie = PoliczKare(
        dzien=date(2028, 1, 1),
        naruszenie=Naruszenie.NIE_WYSTAWIONO_W_KSEF,
        sposob=SposobWystawienia.POZA_KSEF,
        podatek=Decimal("230"),
        naleznosc=Decimal("1230"),
        doreczono_decyzje=None,
    )
    assert _granica(kara_oblicz(_kontekst(), polecenie)) == Decimal("230")


def test_operacja_kara_z_przykladu_008_zwraca_odmowe() -> None:
    polecenie = PoliczKare(
        dzien=date(2028, 1, 3),
        naruszenie=Naruszenie.NIE_WYSTAWIONO_W_KSEF,
        sposob=SposobWystawienia.POZA_KSEF,
        podatek=Decimal(-1),
        naleznosc=Decimal("1230"),
        doreczono_decyzje=None,
    )
    with pytest.raises(Odmowa) as blad:
        kara_oblicz(_kontekst(), polecenie)
    assert blad.value.kod == "faktury.kwota_ujemna"
