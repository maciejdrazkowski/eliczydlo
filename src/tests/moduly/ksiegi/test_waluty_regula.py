"""Reguły walut (N08-2-4): kurs operacji i wycena pozycji na dzień bilansowy, wartości przepisane z przykładów."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ksiegi.dane_waluty import DaneKursuOperacji, DaneWyceny, RodzajOperacjiWalutowej, StronaBilansu
from eliczydlo.moduly.ksiegi.reguly_waluty import KODY_ODMOW, WYBOR_KURS_OPERACJI, WYBOR_WYCENY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
CECHY = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
DZIEN_OPERACJI = date(2026, 12, 10)
DZIEN_BILANSOWY = date(2026, 12, 31)


def _kurs(
    rodzaj: RodzajOperacjiWalutowej,
    kwota: str,
    zastosowany: str | None = None,
    sredni: str | None = None,
    data_kursu: date | None = None,
) -> Obliczenie:
    dane = DaneKursuOperacji(
        rodzaj=rodzaj,
        dzien_operacji=DZIEN_OPERACJI,
        kwota_waluty=Decimal(kwota),
        kurs_zastosowany=None if zastosowany is None else Decimal(zastosowany),
        kurs_sredni=None if sredni is None else Decimal(sredni),
        data_kursu=data_kursu,
    )
    return policz(WYBOR_KURS_OPERACJI, dane, cechy=CECHY, na_dzien=DZIEN_OPERACJI, przepisy=PRZEPISY)


def _wycena(
    strona: StronaBilansu,
    kwota: str,
    kurs: str,
    data_kursu: date,
    ksiegowa: str,
) -> Obliczenie:
    dane = DaneWyceny(
        strona=strona,
        kwota_waluty=Decimal(kwota),
        kurs_sredni=Decimal(kurs),
        data_kursu=data_kursu,
        wartosc_ksiegowa=Decimal(ksiegowa),
    )
    return policz(WYBOR_WYCENY, dane, cechy=CECHY, na_dzien=DZIEN_BILANSOWY, przepisy=PRZEPISY)


def _odmowa(funkcja: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        funkcja()
    return blad.value.kod


# Przykład 1 z N08-2-4: kupno po kursie z transakcji.
def test_kupno_po_kursie_zastosowanym_daje_4310() -> None:
    wynik = _kurs(RodzajOperacjiWalutowej.KUPNO_SPRZEDAZ_WALUT, "1000", zastosowany="4.3100")
    assert wynik.kwota("wartosc").wartosc == Decimal("4310.00")
    assert wynik.ustalenie("kurs_rodzaj").wartosc == "ZASTOSOWANY"


# Przykład 2: kupno bez kursu z transakcji nie ma czym się rozliczyć.
def test_kupno_bez_kursu_zastosowanego_odmawia() -> None:
    kod = _odmowa(lambda: _kurs(RodzajOperacjiWalutowej.KUPNO_SPRZEDAZ_WALUT, "1000"))
    assert kod == "ksiegi.brak_kursu_zastosowanego"


# Przykład 3: zapłata bez kursu banku idzie po średnim kursie z 9.12.
def test_zaplata_bez_kursu_banku_daje_4251_20_po_sredni_kurs() -> None:
    wynik = _kurs(
        RodzajOperacjiWalutowej.ZAPLATA, "1000", sredni="4.2512", data_kursu=date(2026, 12, 9)
    )
    assert wynik.kwota("wartosc").wartosc == Decimal("4251.20")
    assert wynik.ustalenie("kurs_rodzaj").wartosc == "SREDNI"


# Przykład 4: zapłata z kursem banku 4,2000 daje 4 200,00 zł.
def test_zaplata_po_kursie_banku_daje_4200() -> None:
    wynik = _kurs(RodzajOperacjiWalutowej.ZAPLATA, "1000", zastosowany="4.2000")
    assert wynik.kwota("wartosc").wartosc == Decimal("4200.00")


# Przykład 5 i 6: pozostała operacja, zaokrąglenie od połowy do grosza.
@pytest.mark.parametrize(("kwota", "oczekiwana"), [("10.00", "42.51"), ("10.10", "42.93")])
def test_pozostala_operacja_zaokragla_do_grosza(kwota: str, oczekiwana: str) -> None:
    wynik = _kurs(RodzajOperacjiWalutowej.POZOSTALA, kwota, sredni="4.2505", data_kursu=date(2026, 12, 9))
    assert wynik.kwota("wartosc").wartosc == Decimal(oczekiwana)


# Przykład 7 i 8: kurs z tego dnia albo późniejszy nie jest z dnia poprzedzającego.
@pytest.mark.parametrize("data_kursu", [date(2026, 12, 10), date(2026, 12, 11)])
def test_sredni_kurs_nie_z_dnia_przed_odmawia(data_kursu: date) -> None:
    kod = _odmowa(
        lambda: _kurs(RodzajOperacjiWalutowej.POZOSTALA, "10.00", sredni="4.2505", data_kursu=data_kursu)
    )
    assert kod == "ksiegi.kurs_nie_z_dnia_poprzedzajacego"


# Przykład 9: należność 1 000 EUR po 4,3000 to 4 300,00 zł, księgowa 4 251,20 zł: zysk 48,80 zł.
def test_naleznosc_daje_zysk_48_80() -> None:
    wynik = _wycena(StronaBilansu.AKTYWO, "1000", "4.3000", DZIEN_BILANSOWY, "4251.20")
    assert wynik.kwota("wartosc_bilansowa").wartosc == Decimal("4300.00")
    assert wynik.kwota("przychod_finansowy").wartosc == Decimal("48.80")
    assert wynik.kwota("koszt_finansowy").wartosc == Decimal("0.00")
    assert wynik.ustalenie("zysk").wartosc is True


# Przykład 10: zobowiązanie przy tych samych danych to koszt 48,80 zł.
def test_zobowiazanie_daje_koszt_48_80() -> None:
    wynik = _wycena(StronaBilansu.PASYWO, "1000", "4.3000", DZIEN_BILANSOWY, "4251.20")
    assert wynik.kwota("przychod_finansowy").wartosc == Decimal("0.00")
    assert wynik.kwota("koszt_finansowy").wartosc == Decimal("48.80")


# Przykład 11, 12 i 13: znak skutku przy różnicy 0,01 zł.
@pytest.mark.parametrize(
    ("ksiegowa", "przychod", "koszt"),
    [("4299.99", "0.01", "0.00"), ("4300.00", "0.00", "0.00"), ("4300.01", "0.00", "0.01")],
)
def test_znak_skutku_przy_grosz_roznicy(ksiegowa: str, przychod: str, koszt: str) -> None:
    wynik = _wycena(StronaBilansu.AKTYWO, "1000", "4.3000", DZIEN_BILANSOWY, ksiegowa)
    assert wynik.kwota("przychod_finansowy").wartosc == Decimal(przychod)
    assert wynik.kwota("koszt_finansowy").wartosc == Decimal(koszt)


# Przykład 14: kurs z 30.12, ostatni dzień przed dniem bilansowym, daje ten sam wynik co przykład 9.
def test_kurs_z_dnia_przed_dniem_bilansowym_jak_przyklad_9() -> None:
    wynik = _wycena(StronaBilansu.AKTYWO, "1000", "4.3000", date(2026, 12, 30), "4251.20")
    assert wynik.kwota("przychod_finansowy").wartosc == Decimal("48.80")


# Przykład 15: kurs z 1.01.2027 po dniu bilansowym odmawia.
def test_kurs_po_dniu_bilansowym_odmawia() -> None:
    kod = _odmowa(lambda: _wycena(StronaBilansu.AKTYWO, "1000", "4.3000", date(2027, 1, 1), "4251.20"))
    assert kod == "ksiegi.kurs_po_dniu_wyceny"


# Przykład 16: 0,50 po 4,2900 to 2,145, czyli 2,15 zł; księgowa 2,00, zysk 0,15 zł.
def test_zaokraglenie_2_145_daje_2_15() -> None:
    wynik = _wycena(StronaBilansu.AKTYWO, "0.50", "4.2900", DZIEN_BILANSOWY, "2.00")
    assert wynik.kwota("wartosc_bilansowa").wartosc == Decimal("2.15")
    assert wynik.kwota("przychod_finansowy").wartosc == Decimal("0.15")


def test_kody_odmow_reguly_sa_w_spisie() -> None:
    assert set(KODY_ODMOW) == {
        "ksiegi.brak_kursu_zastosowanego",
        "ksiegi.kurs_nie_z_dnia_poprzedzajacego",
        "ksiegi.kurs_po_dniu_wyceny",
    }
