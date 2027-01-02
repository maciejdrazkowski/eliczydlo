"""Ulgi WOT i robotyzacja w PIT: przykłady z planu N02-4-5, liczone z art. 26he i 52jb ustawy o PIT.

Oczekiwane wartości są przepisane z tabeli przykładów i nie są liczone funkcją testowaną.
Kolumny: odliczenie to `odliczenie`, reszta to `reszta_roku.0`, zapis to `do_zapisu.0`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    DaneRobotyzacja,
    DaneWot,
    DaneZbyciaRobota,
    ResztaUlgiZLat,
    Wielkosc,
    Zolnierz,
    ZbycieRobota,
)
from eliczydlo.moduly.pit.reguly_ulgi_wot_roboty import DOLICZENIE_ROBOTYZACJA, ULGA_ROBOTYZACJA, ULGA_WOT
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

# Pesel z sumą kontrolną, którego program nie sprawdza w samych regułach.
PESEL = "44051401458"

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)

# Rachunki dla roku 2026 liczy się na koniec roku, a robotyzację z 2027 r. na koniec 2027 r.
DZIEN_2026 = date(2026, 12, 31)
DZIEN_2027 = date(2027, 12, 31)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _zolnierz(
    sluzba_od: date,
    *,
    sluzba_do: date | None = None,
    zatrudniony_od: date = date(2026, 1, 1),
    zatrudniony_do: date | None = None,
    placa: bool = True,
    wspolnik: bool = False,
) -> Zolnierz:
    return Zolnierz(
        pesel=PESEL,
        sluzba_od=sluzba_od,
        sluzba_do=sluzba_do,
        zatrudniony_od=zatrudniony_od,
        zatrudniony_do=zatrudniony_do,
        placa_co_najmniej_minimalna=placa,
        wspolnik_spolki=wspolnik,
    )


def _wot(
    *pozycje: Zolnierz,
    wielkosc: Wielkosc = Wielkosc.INNA,
    dochod: str = "500000",
    udzial: tuple[int, int] = (1, 1),
    reszty: tuple[ResztaUlgiZLat, ...] = (),
) -> DaneWot:
    # Dochód z działalności równa się dochodowi dostępnemu, jeśli przykład nie mówi inaczej.
    return DaneWot(
        wielkosc=wielkosc,
        pozycje=pozycje,
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
        reszty=reszty,
    )


def _robotyzacja(
    *,
    koszty: str,
    wylaczone: str = "0",
    zwrocone: str = "0",
    zwolnione: str = "0",
    udzial: tuple[int, int] = (1, 1),
    dochod: str = "500000",
    reszty: tuple[ResztaUlgiZLat, ...] = (),
) -> DaneRobotyzacja:
    return DaneRobotyzacja(
        koszty=Decimal(koszty),
        koszty_wylaczone=Decimal(wylaczone),
        zwrocone_lub_odliczone=Decimal(zwrocone),
        w_dochodzie_zwolnionym=Decimal(zwolnione),
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
        reszty=reszty,
    )


def _reszta(koniec: date, kwota: str) -> ResztaUlgiZLat:
    return ResztaUlgiZLat(koniec_roku_liczenia=koniec, kwota=Decimal(kwota))


def _licz[D](
    przepisy: Przepisy, regula: Wybor[D], dane: D, *, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN_2026
) -> Obliczenie:
    return policz(regula, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# W1 do W28: przykłady WOT z planu. Pierwsza kolumna to dane, druga to oczekiwane odliczenie.
PRZYKLADY_WOT = [
    pytest.param(_wot(_zolnierz(date(2026, 1, 1))), "0", id="W1"),
    pytest.param(_wot(_zolnierz(date(2025, 12, 31))), "12000", id="W2"),
    pytest.param(_wot(_zolnierz(date(2025, 12, 30))), "12000", id="W3"),
    pytest.param(_wot(_zolnierz(date(2024, 12, 31))), "15000", id="W4"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31))), "18000", id="W5"),
    pytest.param(_wot(_zolnierz(date(2022, 12, 31))), "21000", id="W6"),
    pytest.param(_wot(_zolnierz(date(2021, 12, 31))), "24000", id="W7"),
    pytest.param(_wot(_zolnierz(date(2025, 1, 1))), "12000", id="W8"),
    pytest.param(_wot(_zolnierz(date(2024, 12, 30))), "15000", id="W9"),
    pytest.param(_wot(_zolnierz(date(2024, 1, 1))), "15000", id="W10"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 30))), "18000", id="W11"),
    pytest.param(_wot(_zolnierz(date(2023, 1, 1))), "18000", id="W12"),
    pytest.param(_wot(_zolnierz(date(2022, 12, 30))), "21000", id="W13"),
    pytest.param(_wot(_zolnierz(date(2022, 1, 1))), "21000", id="W14"),
    pytest.param(_wot(_zolnierz(date(2021, 12, 30))), "24000", id="W15"),
    pytest.param(
        _wot(_zolnierz(date(2023, 12, 31), zatrudniony_od=date(2026, 2, 15)), wielkosc=Wielkosc.MIKRO_LUB_MALY),
        "22500",
        id="W16",
    ),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31)), wielkosc=Wielkosc.CO_NAJMNIEJ_5_ETATOW), "21600", id="W17"),
    pytest.param(
        _wot(_zolnierz(date(2023, 12, 31), zatrudniony_do=date(2026, 6, 30))), "7500", id="W18"
    ),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31), placa=False)), "0", id="W19"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31), wspolnik=True)), "0", id="W20"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31)), dochod="10000"), "10000", id="W21"),
    pytest.param(_wot(reszty=(_reszta(date(2021, 12, 31), "8000"),)), "8000", id="W22"),
    pytest.param(_wot(reszty=(_reszta(date(2020, 12, 31), "8000"),)), "0", id="W23"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31), sluzba_do=date(2026, 12, 30))), "0", id="W24"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31), sluzba_do=date(2026, 12, 31))), "18000", id="W25"),
    pytest.param(_wot(_zolnierz(date(2023, 12, 31), sluzba_do=date(2027, 1, 1))), "18000", id="W26"),
    pytest.param(_wot(_zolnierz(date(2025, 12, 31)), udzial=(6, 7)), "10285.71", id="W27"),
    pytest.param(_wot(_zolnierz(date(2025, 12, 31)), udzial=(3, 256)), "140.63", id="W28"),
]


@pytest.mark.parametrize(("dane", "odliczenie"), PRZYKLADY_WOT)
def test_przyklady_wot(przepisy: Przepisy, dane: DaneWot, odliczenie: str) -> None:
    assert _licz(przepisy, ULGA_WOT, dane).kwota("odliczenie").wartosc == Decimal(odliczenie)


# W21: z dochodu 10 000 zł odlicza się 10 000 zł, a 8 000 zł zostaje na kolejne lata.
def test_w21_reszta_zostaje_8000(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, ULGA_WOT, _wot(_zolnierz(date(2023, 12, 31)), dochod="10000"))
    assert wynik.kwota("reszta_roku.0").wartosc == Decimal("8000")
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal("18000")


# W22: reszta z 2021 r. liczy się, bo z 5 lat wychodzi 31.12.2026 r., który jest jeszcze w terminie.
def test_w22_reszta_w_terminie_liczy_sie(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, ULGA_WOT, _wot(reszty=(_reszta(date(2021, 12, 31), "8000"),)))
    assert wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("8000")


# Przy wielkości firmy bez żadnych zmian mnożnik 1 nie wpływa na kwotę.
def test_inna_firma_nie_podwyzsza_kwoty(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, ULGA_WOT, _wot(_zolnierz(date(2023, 12, 31)), wielkosc=Wielkosc.INNA))
    assert wynik.kwota("odliczenie").wartosc == Decimal("18000")


# Ulga WOT na ryczałcie i u wspólnika odmawia z kodem z zestawu A.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.ulga_nie_na_ryczalcie", id="ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_u_wspolnika", id="spolka-cywilna"),
    ],
)
def test_wot_bez_ulgi_dla_formy_odmawia(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, ULGA_WOT, _wot(_zolnierz(date(2023, 12, 31))), cechy=cechy)
    assert blad.value.kod == kod


# Robotyzacja na ryczałcie i u wspólnika też odmawia, bo jest w zestawie A.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.ulga_nie_na_ryczalcie", id="ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_u_wspolnika", id="spolka-cywilna"),
    ],
)
def test_robotyzacja_bez_ulgi_dla_formy_odmawia(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, ULGA_ROBOTYZACJA, _robotyzacja(koszty="200000"), cechy=cechy)
    assert blad.value.kod == kod


# B1 do B11: przykłady robotyzacji z planu. Dane i oczekiwane odliczenie (ostatni argument).
PRZYKLADY_ROBOTYZACJA = [
    pytest.param(_robotyzacja(koszty="200000", wylaczone="50000"), DZIEN_2026, "75000", id="B1"),
    pytest.param(_robotyzacja(koszty="200000", wylaczone="50000"), DZIEN_2027, "100000", id="B2"),
    pytest.param(_robotyzacja(koszty="200000", dochod="60000"), DZIEN_2026, "60000", id="B3"),
    pytest.param(_robotyzacja(koszty="200000"), date(2036, 12, 31), "100000", id="B4"),
    pytest.param(
        _robotyzacja(koszty="200000", reszty=(_reszta(date(2036, 12, 31), "40000"),)),
        date(2037, 12, 31),
        "40000",
        id="B5",
    ),
    pytest.param(_robotyzacja(koszty="100.01"), DZIEN_2027, "50.01", id="B10"),
    pytest.param(_robotyzacja(koszty="100.01", udzial=(4, 5)), DZIEN_2027, "40.00", id="B11"),
]


@pytest.mark.parametrize(("dane", "dzien", "odliczenie"), PRZYKLADY_ROBOTYZACJA)
def test_przyklady_robotyzacja(przepisy: Przepisy, dane: DaneRobotyzacja, dzien: date, odliczenie: str) -> None:
    assert _licz(przepisy, ULGA_ROBOTYZACJA, dane, dzien=dzien).kwota("odliczenie").wartosc == Decimal(odliczenie)


# B3: z dochodu 60 000 zł odlicza się 60 000 zł, 40 000 zł zostaje, a zapis daje cały rok, czyli 100 000 zł.
def test_b3_reszta_i_zapis(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, ULGA_ROBOTYZACJA, _robotyzacja(koszty="200000", dochod="60000"))
    assert wynik.kwota("reszta_roku.0").wartosc == Decimal("40000")
    assert wynik.kwota("do_zapisu.0").wartosc == Decimal("100000")


# B5: po końcu okresu bieżąca kwota wynosi zero, ale reszta z 31.12.2036 r. dalej się odlicza.
def test_b5_po_okresie_reszta_trwa(przepisy: Przepisy) -> None:
    dane = _robotyzacja(koszty="200000", reszty=(_reszta(date(2036, 12, 31), "40000"),))
    wynik = _licz(przepisy, ULGA_ROBOTYZACJA, dane, dzien=date(2037, 12, 31))
    assert wynik.kwota("kwota_roku.0").wartosc == Decimal("0")
    assert wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("40000")


# Robotyzacja z wyłączeniami liczy się tylko do 2026 r. Od 2027 r. ust. 5a nie istnieje, więc B2 daje 100 000 zł.
def test_b2_wylaczenia_nie_dzialaja_od_2027(przepisy: Przepisy) -> None:
    dane = _robotyzacja(koszty="200000", wylaczone="50000")
    assert _licz(przepisy, ULGA_ROBOTYZACJA, dane, dzien=DZIEN_2027).kwota("odliczenie").wartosc == Decimal("100000")


# B7 do B9: doliczenie przy zbyciu przed końcem amortyzacji, odliczono 10 000 zł, koniec 30.06.2028 r.
@pytest.mark.parametrize(
    ("zbycie", "wynik"),
    [
        pytest.param(date(2028, 6, 29), "10000", id="B7-przed-koncem"),
        pytest.param(date(2028, 6, 30), "0", id="B8-w-dniu-konca"),
        pytest.param(date(2028, 7, 1), "0", id="B9-po-koncu"),
    ],
)
def test_doliczenie_robotyzacja_przed_koncem_amortyzacji(przepisy: Przepisy, zbycie: date, wynik: str) -> None:
    dane = DaneZbyciaRobota(
        pozycje=(
            ZbycieRobota(
                dzien_zbycia=zbycie,
                koniec_amortyzacji=date(2028, 6, 30),
                rok_odliczenia=2026,
                odliczono_od_skladnika=Decimal("10000"),
            ),
        )
    )
    assert _licz(przepisy, DOLICZENIE_ROBOTYZACJA, dane, dzien=date(2028, 12, 31)).kwota("doliczenie").wartosc == (
        Decimal(wynik)
    )


# B12: doliczenie na ryczałcie też działa, a program dopisuje uwagę, w którym zeznaniu wykazać kwotę.
def test_b12_doliczenie_na_ryczalcie_z_uwaga(przepisy: Przepisy) -> None:
    dane = DaneZbyciaRobota(
        pozycje=(
            ZbycieRobota(
                dzien_zbycia=date(2028, 6, 29),
                koniec_amortyzacji=date(2028, 6, 30),
                rok_odliczenia=2026,
                odliczono_od_skladnika=Decimal("10000"),
            ),
        )
    )
    wynik = _licz(przepisy, DOLICZENIE_ROBOTYZACJA, dane, cechy=JDG_RYCZALT, dzien=date(2028, 12, 31))
    assert wynik.kwota("doliczenie").wartosc == Decimal("10000")
    assert wynik.ustalenie("uwaga_ryczalt").wartosc is True
