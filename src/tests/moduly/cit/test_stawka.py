"""Mały podatnik i stawka CIT na prawdziwych danych przepisu: limit art. 4a pkt 10, 9 % i 19 % według art. 19, wyłączenia z ust. 1a i 1c."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane import StatusCit
from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik, DaneStawka, Utworzenie, WkladDoInnego
from eliczydlo.moduly.cit.reguly_stawka import WYBOR_MALY_PODATNIK, WYBOR_STAWKA
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))


def _maly(przychod: str, kurs: str = "4.2587") -> tuple[Decimal, bool]:
    obliczenie = policz(
        WYBOR_MALY_PODATNIK,
        DaneMalyPodatnik(przychod_z_vat_poprzedni_rok=Decimal(przychod), kurs_euro=Decimal(kurs)),
        cechy=SPOLKA_CIT,
        na_dzien=date(2026, 12, 31),
        przepisy=wczytaj_przepisy(),
    )
    return obliczenie.kwota("limit_zl").wartosc, bool(obliczenie.ustalenie("maly_podatnik").wartosc)


def _stawka(
    rok: Okres = ROK_2026,
    status: StatusCit = StatusCit.MALY,
    numer_roku: int = 5,
    przychody: str = "100000",
    kurs: str = "4.21",
    utworzenie: Utworzenie = Utworzenie.ZWYKLE,
    wklad_otrzymany: str | None = None,
    kurs_wkladu_otrzymanego: str | None = None,
    wklad_do_innego: WkladDoInnego = WkladDoInnego.BRAK,
    wklad_wniesiony: str | None = None,
    kurs_wkladu_wniesionego: str | None = None,
) -> tuple[str, str]:
    """Stawka innych źródeł i zysków kapitałowych. Domyślnie mały podatnik w 2026 r., kurs 4,21, przychody 100 000."""
    dane = DaneStawka(
        rok=rok,
        status=status,
        numer_roku=numer_roku,
        przychody_roku=Decimal(przychody),
        kurs_roku=Decimal(kurs),
        utworzenie=utworzenie,
        wklad_otrzymany=None if wklad_otrzymany is None else Decimal(wklad_otrzymany),
        kurs_wkladu_otrzymanego=None if kurs_wkladu_otrzymanego is None else Decimal(kurs_wkladu_otrzymanego),
        wklad_do_innego=wklad_do_innego,
        wklad_wniesiony=None if wklad_wniesiony is None else Decimal(wklad_wniesiony),
        kurs_wkladu_wniesionego=None if kurs_wkladu_wniesionego is None else Decimal(kurs_wkladu_wniesionego),
    )
    obliczenie = policz(WYBOR_STAWKA, dane, cechy=SPOLKA_CIT, na_dzien=rok.do, przepisy=wczytaj_przepisy())
    return str(obliczenie.kwota("stawka").wartosc), str(obliczenie.kwota("stawka_kapitalowe").wartosc)


@pytest.mark.parametrize(
    ("przychod", "limit_zl", "maly"),
    [("8516999", "8517000", True), ("8517000", "8517000", True), ("8517001", "8517000", False)],
)
def test_maly_podatnik_limit_zaokraglony_do_tysiecy(przychod: str, limit_zl: str, maly: bool) -> None:
    # Kurs 4,2587: 2 000 000 × 4,2587 = 8 517 400 zł, po zaokrągleniu do 1000 zł 8 517 000 zł.
    wynik_limit, wynik_maly = _maly(przychod)
    assert wynik_limit == Decimal(limit_zl)
    assert wynik_maly is maly


@pytest.mark.parametrize(
    ("przychody", "stawka"),
    [
        ("8419999", "0.09"),
        ("8420000", "0.09"),
        ("8420001", "0.19"),
    ],
)
def test_stawka_dziewiec_procent_do_limitu_rownego_wlacznie(przychody: str, stawka: str) -> None:
    # Kurs 4,21 daje limit 8 420 000 zł dla 12 pełnych miesięcy.
    assert _stawka(przychody=przychody) == (stawka, "0.19")


def test_stawka_rozpoczynajacy_osiemnascie_miesiecy_w_limicie() -> None:
    # 2 000 000 × 18 / 12 = 3 000 000 euro × 4,21 = 12 630 000 zł, w limicie.
    rok = Okres(date(2026, 7, 1), date(2027, 12, 31))
    assert _stawka(rok=rok, status=StatusCit.ROZPOCZYNAJACY, numer_roku=1, przychody="12630000") == ("0.09", "0.19")


def test_stawka_rozpoczynajacy_pierwszy_rok_siedem_pelnych_miesiecy() -> None:
    # 1 166 666,67 euro × 4,2345 = 4 940 250 zł, zaokrąglone do 4 940 000 zł.
    rok = Okres(date(2026, 5, 20), date(2026, 12, 31))
    wynik = _stawka(rok=rok, status=StatusCit.ROZPOCZYNAJACY, numer_roku=1, przychody="4940000", kurs="4.2345")
    assert wynik == ("0.09", "0.19")


def test_stawka_trzydziesci_dni_liczy_sie_jako_miesiac() -> None:
    # 166 666,67 euro × 4,21 = 701 666,67 zł, zaokrąglone do 702 000 zł.
    rok = Okres(date(2026, 12, 2), date(2026, 12, 31))
    assert _stawka(rok=rok, status=StatusCit.ROZPOCZYNAJACY, numer_roku=1, przychody="702000") == ("0.09", "0.19")


def test_stawka_dwadziescia_dziewiec_dni_bez_miesiaca_daje_zero_limitu() -> None:
    rok = Okres(date(2026, 12, 3), date(2026, 12, 31))
    assert _stawka(rok=rok, status=StatusCit.ROZPOCZYNAJACY, numer_roku=1, przychody="1") == ("0.19", "0.19")


def test_stawka_pozostaly_podatnik_dostaje_dziewietnascie_procent() -> None:
    assert _stawka(status=StatusCit.POZOSTALY) == ("0.19", "0.19")


def test_stawka_rozpoczynajacy_w_drugim_roku_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _stawka(status=StatusCit.ROZPOCZYNAJACY, numer_roku=2)
    assert blad.value.kod == "cit.status_nieaktualny"
    assert blad.value.pole == "status"


@pytest.mark.parametrize(("numer_roku", "stawka"), [(2, "0.19"), (3, "0.09")])
def test_przeksztalcenie_wylacza_dziewiec_procent_w_pierwszych_dwoch_latach(numer_roku: int, stawka: str) -> None:
    wynik = _stawka(numer_roku=numer_roku, utworzenie=Utworzenie.PRZEKSZTALCENIE_POLACZENIE_PODZIAL)
    assert wynik == (stawka, "0.19")


def test_majatek_z_likwidacji_wylacza_dziewiec_procent_w_drugim_roku() -> None:
    assert _stawka(numer_roku=2, utworzenie=Utworzenie.MAJATEK_Z_LIKWIDACJI) == ("0.19", "0.19")


@pytest.mark.parametrize("wklad_do_innego", [WkladDoInnego.PODZIAL, WkladDoInnego.MAJATEK_Z_LIKWIDACJI])
def test_podzial_i_majatek_z_likwidacji_do_innego_wylaczaja_dziewiec_procent(wklad_do_innego: WkladDoInnego) -> None:
    assert _stawka(wklad_do_innego=wklad_do_innego) == ("0.19", "0.19")


@pytest.mark.parametrize(("wklad", "stawka"), [("42999", "0.09"), ("43000", "0.19"), ("43001", "0.19")])
def test_wklad_zalozycieli_prog_rownosc_wlacza_wylaczenie(wklad: str, stawka: str) -> None:
    # Kurs 4,2586: 10 000 euro × 4,2586 = 42 586 zł, zaokrąglone do 43 000 zł. Rok 1, więc wyłączenie działa.
    wynik = _stawka(
        numer_roku=1,
        utworzenie=Utworzenie.WKLAD_ZALOZYCIELI,
        wklad_otrzymany=wklad,
        kurs_wkladu_otrzymanego="4.2586",
    )
    assert wynik == (stawka, "0.19")


@pytest.mark.parametrize(("wklad", "stawka"), [("42999", "0.09"), ("43000", "0.09"), ("43001", "0.19")])
def test_wklad_po_utworzeniu_prog_przekroczony_wylacza(wklad: str, stawka: str) -> None:
    wynik = _stawka(
        numer_roku=2,
        utworzenie=Utworzenie.WKLAD_PO_UTWORZENIU,
        wklad_otrzymany=wklad,
        kurs_wkladu_otrzymanego="4.2586",
    )
    assert wynik == (stawka, "0.19")


@pytest.mark.parametrize(("wklad", "stawka"), [("42999", "0.09"), ("43000", "0.09"), ("43001", "0.19")])
def test_wklad_do_innego_prog_przekroczony_wylacza(wklad: str, stawka: str) -> None:
    wynik = _stawka(
        wklad_do_innego=WkladDoInnego.WKLAD,
        wklad_wniesiony=wklad,
        kurs_wkladu_wniesionego="4.2586",
    )
    assert wynik == (stawka, "0.19")


@pytest.mark.parametrize(("kurs", "prog_zl"), [("4.2450", "42000"), ("4.2500", "43000")])
def test_prog_wkladu_zaokragla_do_tysiecy(kurs: str, prog_zl: str) -> None:
    # 10 000 euro × 4,2450 = 42 450 zł, w dół do 42 000 zł. Dla 4,2500 to 42 500 zł, w górę do 43 000 zł.
    dane = DaneStawka(
        rok=ROK_2026,
        status=StatusCit.MALY,
        numer_roku=2,
        przychody_roku=Decimal("100000"),
        kurs_roku=Decimal("4.21"),
        utworzenie=Utworzenie.WKLAD_PO_UTWORZENIU,
        wklad_otrzymany=Decimal("1"),
        kurs_wkladu_otrzymanego=Decimal(kurs),
        wklad_do_innego=WkladDoInnego.BRAK,
        wklad_wniesiony=None,
        kurs_wkladu_wniesionego=None,
    )
    obliczenie = policz(WYBOR_STAWKA, dane, cechy=SPOLKA_CIT, na_dzien=ROK_2026.do, przepisy=wczytaj_przepisy())
    assert obliczenie.kwota("prog_wkladu_zl").wartosc == Decimal(prog_zl)
