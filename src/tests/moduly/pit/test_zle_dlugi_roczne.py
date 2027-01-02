"""Złe długi w PIT: wynik roku z resztami i przeniesieniem. Oczekiwane wartości liczone ręcznie z art. 26i."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_zle_dlugi import DaneZlychDlugow, ResztaDlugu
from eliczydlo.moduly.pit.podstawy import PIT_26I_1, PIT_26I_4, PIT_26I_7
from eliczydlo.moduly.pit.reguly_zle_dlugi import ZLE_DLUGI_ROCZNE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

# Rachunki liczone na koniec 2026 roku. Reszta z 2025 r. jest wtedy ważna, a z 2022 r. już nie.
DZIEN = date(2026, 12, 31)


def _cechy(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.CZYNNY)


JDG_KPIR_SKALA = _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)

# Bez straty, bez reszt: podstawa 10 000 zł i żadnych wierzytelności ani zobowiązań.
BAZA = DaneZlychDlugow(
    podstawa_po_ulgach=Decimal("10000"),
    strata_ze_zrodla=Decimal("0"),
    wierzytelnosci=Decimal("0"),
    zobowiazania=Decimal("0"),
    wierzytelnosci_uregulowane=Decimal("0"),
    zobowiazania_uregulowane=Decimal("0"),
    reszty=(),
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _roczne(przepisy: Przepisy, d: DaneZlychDlugow, cechy: Cechy = JDG_KPIR_SKALA) -> Obliczenie:
    return policz(ZLE_DLUGI_ROCZNE, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


# Strata 1 000 zł, wierzytelności 5 000 zł, zobowiązania 3 000 zł. Najpierw zwiększenie straty do 6 000 zł,
# potem zmniejszenie o 3 000 zł: strata po wynosi 3 000 zł, a podstawa się nie zmienia (ust. 2 pkt 1 i 2).
def test_strata_najpierw_zwieksza_potem_zmniejsza(przepisy: Przepisy) -> None:
    dane = replace(
        BAZA,
        podstawa_po_ulgach=Decimal("0"),
        strata_ze_zrodla=Decimal("1000"),
        wierzytelnosci=Decimal("5000"),
        zobowiazania=Decimal("3000"),
    )
    wynik = _roczne(przepisy, dane)
    assert wynik.kwota("strata_po").wartosc == Decimal("3000")
    assert wynik.kwota("zwiekszenie").wartosc == Decimal("0")
    assert wynik.kwota("zmniejszenie").wartosc == Decimal("0")
    assert wynik.kwota("reszta_razem").wartosc == Decimal("0")


# Podstawa 10 000 zł, zobowiązania 5 000 zł, wierzytelności 12 000 zł. Bez straty prawo roku zmniejsza podstawę
# do 10 000 zł, a 2 000 zł niewykorzystanego prawa przechodzi dalej. Zobowiązania podnoszą podstawę o 5 000 zł.
def test_bez_straty_prawo_roku_ponad_podstawe_zostawia_reszte(przepisy: Przepisy) -> None:
    dane = replace(BAZA, wierzytelnosci=Decimal("12000"), zobowiazania=Decimal("5000"))
    wynik = _roczne(przepisy, dane)
    assert wynik.kwota("zmniejszenie_roku").wartosc == Decimal("10000")
    assert wynik.kwota("zwiekszenie").wartosc == Decimal("5000")
    assert wynik.kwota("strata_po").wartosc == Decimal("0")
    assert wynik.kwota("reszta_razem").wartosc == Decimal("2000")


# Podstawa 50 000 zł, prawo roku 30 000 zł, reszta z 2025 r. 40 000 zł. Prawo roku idzie pierwsze, a ze starej reszty
# przechodzi 20 000 zł, bo ust. 3 pozwala przenieść prawo roku tylko wtedy, gdy samo jest wyższe od podstawy.
def test_prawo_roku_przed_reszta_z_poprzedniego_roku(przepisy: Przepisy) -> None:
    dane = replace(
        BAZA,
        podstawa_po_ulgach=Decimal("50000"),
        wierzytelnosci=Decimal("30000"),
        reszty=(ResztaDlugu(rok_prawa=2025, kwota=Decimal("40000")),),
    )
    wynik = _roczne(przepisy, dane)
    assert wynik.kwota("zmniejszenie_roku").wartosc == Decimal("30000")
    assert wynik.kwota("zmniejszenie_z_lat").wartosc == Decimal("20000")
    assert wynik.kwota("zmniejszenie").wartosc == Decimal("50000")
    assert wynik.kwota("reszta_razem").wartosc == Decimal("20000")


# Reszta z 2023 r. wygasa 31.12.2026 (3 lata od końca roku), więc na ten dzień jest jeszcze ważna.
# Reszta z 2022 r. wygasła 31.12.2025, więc nie zmniejsza podstawy.
@pytest.mark.parametrize(
    ("rok", "wazna", "ile_zmniejszenia_z_lat"),
    [(2023, True, Decimal("20000")), (2022, False, Decimal("0"))],
)
def test_reszta_wazna_do_3_lat_od_konca_roku(
    przepisy: Przepisy, rok: int, wazna: bool, ile_zmniejszenia_z_lat: Decimal
) -> None:
    dane = replace(
        BAZA,
        podstawa_po_ulgach=Decimal("50000"),
        wierzytelnosci=Decimal("30000"),
        reszty=(ResztaDlugu(rok_prawa=rok, kwota=Decimal("40000")),),
    )
    wynik = _roczne(przepisy, dane)
    assert wynik.ustalenie(f"reszta_wazna.{rok}").wartosc is wazna
    assert wynik.kwota("zmniejszenie_z_lat").wartosc == ile_zmniejszenia_z_lat


# Dwie reszty z tego samego roku ważą tyle co jedna na ich sumę, bo ważność zależy tylko od roku.
def test_reszty_z_tego_samego_roku_liczy_sie_razem(przepisy: Przepisy) -> None:
    dwie = replace(
        BAZA,
        podstawa_po_ulgach=Decimal("50000"),
        wierzytelnosci=Decimal("30000"),
        reszty=(
            ResztaDlugu(rok_prawa=2025, kwota=Decimal("15000")),
            ResztaDlugu(rok_prawa=2025, kwota=Decimal("25000")),
        ),
    )
    jedna = replace(dwie, reszty=(ResztaDlugu(rok_prawa=2025, kwota=Decimal("40000")),))
    wynik_dwie = _roczne(przepisy, dwie)
    assert wynik_dwie.kwota("zmniejszenie").wartosc == _roczne(przepisy, jedna).kwota("zmniejszenie").wartosc
    assert wynik_dwie.kwota("reszta_razem").wartosc == Decimal("20000")


# Wierzytelność uregulowana w roku zwiększa podstawę o kwotę odliczoną wcześniej, art. 26i ust. 7. Bez straty
# nic z niej nie zmniejsza podstawy, więc cała kwota jest zwiększeniem.
def test_uregulowane_wierzytelnosci_zwiekszaja_podstawe_z_ust_7(przepisy: Przepisy) -> None:
    wynik = _roczne(przepisy, replace(BAZA, wierzytelnosci_uregulowane=Decimal("8000")))
    assert wynik.kwota("zwiekszenie").wartosc == Decimal("8000")
    assert wynik.kwota("zwiekszenie").przepisy == (PIT_26I_1, PIT_26I_4, PIT_26I_7)


# Kwoty z ujemną wartością nie są danymi, więc reguła odmawia, nie liczy.
@pytest.mark.parametrize(
    ("dane", "pole"),
    [
        (replace(BAZA, strata_ze_zrodla=Decimal("-1")), "strata_ze_zrodla"),
        (replace(BAZA, wierzytelnosci=Decimal("-1")), "wierzytelnosci"),
        (replace(BAZA, reszty=(ResztaDlugu(rok_prawa=2025, kwota=Decimal("-1")),)), "reszty"),
    ],
)
def test_ujemna_kwota_odmawia_kodem(przepisy: Przepisy, dane: DaneZlychDlugow, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _roczne(przepisy, dane)
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == pole


# Przy ryczałcie złe długi rozlicza ustawa o ryczałcie, więc ta reguła daje odmowę z kodem ryczałtu.
def test_ryczalt_odmawia(przepisy: Przepisy) -> None:
    ryczalt = _cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)
    with pytest.raises(Odmowa) as blad:
        _roczne(przepisy, BAZA, cechy=ryczalt)
    assert blad.value.kod == "pit.zle_dlugi_ryczalt"


# Każdy dopuszczalny zestaw cech firmy i wspólnika dostaje odpowiedź wyboru, a nie wyjątek.
@pytest.mark.parametrize("cechy", [*DOPUSZCZALNE, *DOPUSZCZALNE_WSPOLNIKA])
def test_wybor_roczny_odpowiada_na_kazdy_dopuszczalny_zestaw(cechy: Cechy) -> None:
    assert ZLE_DLUGI_ROCZNE.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}
