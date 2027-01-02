"""Składki społeczne za miesiąc. Oczekiwane wartości z wierszy W, C i S, nie z funkcji testowanych."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.zus import usluga_spoleczne
from eliczydlo.moduly.zus.dane_spoleczne import (
    DaneCzesciMiesiaca,
    DanePodstawy,
    DaneSkladek,
    DaneStopyWypadkowej,
    RodzajPodstawy,
    SkladkiMiesiaca,
)
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.reguly_spoleczne import (
    WYBOR_CZESCI_MIESIACA,
    WYBOR_SKLADKI_MIESIACA,
    WYBOR_STOPA_WYPADKOWEJ,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
GRUDZIEN_2026 = Okres.miesiac(2026, 12)
STYCZEN_2027 = Okres.miesiac(2027, 1)
DZIEN_STOPY = date(2026, 12, 31)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "spoleczne.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def _stopa(
    przepisy: ZbiorPrzepisow, liczba: int | None, stopa: Decimal | None = None, dzien: date = DZIEN_STOPY,
) -> Decimal:
    dane = DaneStopyWypadkowej(liczba, stopa)
    wynik = policz(WYBOR_STOPA_WYPADKOWEJ, dane, cechy=JDG, na_dzien=dzien, przepisy=przepisy)
    return wynik.kwota("stopa").wartosc


def _czesc(przepisy: ZbiorPrzepisow, podstawa: str, dni_miesiaca: int, dni_podstawy: int, dzien: date) -> Decimal:
    dane = DaneCzesciMiesiaca(Decimal(podstawa), dni_miesiaca, dni_podstawy)
    wynik = policz(WYBOR_CZESCI_MIESIACA, dane, cechy=JDG, na_dzien=dzien, przepisy=przepisy)
    return wynik.kwota("podstawa_czesci").wartosc


def _dane(
    rodzaj: RodzajPodstawy = RodzajPodstawy.PELNA,
    miesiac: Okres = GRUDZIEN_2026,
    *,
    dni: int = 31,
    niezdolnosci: int = 0,
    zadeklarowana: str | None = None,
    mzp: str | None = None,
    zwolniony: bool = False,
    er: bool = True,
    chorobowe: bool = True,
    wypadkowe: bool = True,
    narastanie: str = "0",
    tytul: RodzajTytulu = RodzajTytulu.DZIALALNOSC,
) -> DaneSkladek:
    podstawa = DanePodstawy(
        rodzaj=rodzaj,
        miesiac=miesiac,
        dni_podlegania=dni,
        dni_niezdolnosci=niezdolnosci,
        podstawa_zadeklarowana=None if zadeklarowana is None else Decimal(zadeklarowana),
        podstawa_mzp=None if mzp is None else Decimal(mzp),
        zwolniony=zwolniony,
    )
    return DaneSkladek(
        tytul=tytul,
        podstawa=podstawa,
        er=er,
        chorobowe=chorobowe,
        wypadkowe=wypadkowe,
        stopa_wypadkowa=DaneStopyWypadkowej(9, None),
        podstawy_er_od_poczatku_roku=Decimal(narastanie),
    )


def _skladki(przepisy: ZbiorPrzepisow, dane: DaneSkladek, miesiac: Okres = GRUDZIEN_2026) -> Obliczenie:
    return policz(WYBOR_SKLADKI_MIESIACA, dane, cechy=JDG, na_dzien=miesiac.do, przepisy=przepisy)


def _kwota(obliczenie: Obliczenie, klucz: str) -> Decimal:
    return obliczenie.kwota(klucz).wartosc


# Stopa wypadkowa (W-01 do W-10). Do 9 ubezpieczonych: 3,33 % × 0,50 = 1,665 %, po zaokrągleniu 1,67 %.


def test_w01_dziewiec_ubezpieczonych_daje_1_67_procent(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 9) == Decimal("0.0167")


def test_w02_osmiu_ubezpieczonych_daje_1_67_procent(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 8) == Decimal("0.0167")


def test_w03_dziesieciu_ubezpieczonych_stopa_z_zus_093_procent(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 10, Decimal("0.0093")) == Decimal("0.0093")


def test_w04_dziesieciu_bez_stopy_z_zus_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _stopa(przepisy, 10)
    assert blad.value.kod == "zus.brak_stopy_wypadkowej"


def test_w05_dolna_granica_039_odrzucona(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _stopa(przepisy, 10, Decimal("0.0039"))
    assert blad.value.kod == "zus.stopa_poza_zakresem"


def test_w05_dolna_granica_040_przyjeta(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 10, Decimal("0.0040")) == Decimal("0.0040")


def test_w05_041_przyjeta(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 10, Decimal("0.0041")) == Decimal("0.0041")


def test_w06_811_przyjeta(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 10, Decimal("0.0811")) == Decimal("0.0811")


def test_w06_812_przyjeta_na_granicy(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 10, Decimal("0.0812")) == Decimal("0.0812")


def test_w06_813_odrzucona(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _stopa(przepisy, 10, Decimal("0.0813"))
    assert blad.value.kod == "zus.stopa_poza_zakresem"


def test_w07_dzien_1_04_2027_bez_wartosci_przepisu(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _stopa(przepisy, 9, dzien=date(2027, 4, 1))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_w08_bez_liczby_stopa_z_zus_093_procent(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, None, Decimal("0.0093")) == Decimal("0.0093")


def test_w09_bez_liczby_i_stopy_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _stopa(przepisy, None)
    assert blad.value.kod == "zus.brak_stopy_wypadkowej"


def test_w10_najstarszy_okres_31_01_2025_daje_1_67_procent(przepisy: ZbiorPrzepisow) -> None:
    assert _stopa(przepisy, 1, dzien=date(2025, 1, 31)) == Decimal("0.0167")


# Część miesiąca (C-01 do C-07). Zaokrąglenie dopiero z wyniku mnożenia i dzielenia przez dni miesiąca (SUS:534).


def test_c01_5652_30_dni_20_dni_podstawy(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "5652.00", 30, 20, date(2026, 6, 30)) == Decimal("3768.00")


def test_c02_2465_76_31_dni_10_dni_podstawy(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "2465.76", 31, 10, date(2027, 1, 31)) == Decimal("795.41")


def test_c03_5652_31_dni_17_dni_podstawy(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "5652.00", 31, 17, date(2027, 1, 31)) == Decimal("3099.48")


def test_c04_2665_80_31_dni_24_dni_podstawy(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "2665.80", 31, 24, date(2027, 1, 31)) == Decimal("2063.85")


def test_c05_630_31_dni_16_dni_podstawy(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "630.00", 31, 16, date(2027, 1, 31)) == Decimal("325.16")


def test_c06_30_dni_podstawy_z_31_dni_miesiaca(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "5652.00", 31, 30, date(2027, 1, 31)) == Decimal("5469.68")


def test_c06_31_dni_podstawy_daje_cala_podstawe(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "5652.00", 31, 31, date(2027, 1, 31)) == Decimal("5652.00")


def test_c06_32_dni_podstawy_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _czesc(przepisy, "5652.00", 31, 32, date(2027, 1, 31))
    assert blad.value.kod == "zus.dni_poza_miesiacem"


def test_c07_zero_dni_daje_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _czesc(przepisy, "5203.80", 31, 0, date(2025, 1, 31)) == Decimal("0.00")


def test_doradca_podstawa_czesci_jak_c01(k: Kontekst) -> None:
    wynik = usluga_spoleczne.podstawa_czesci_miesiaca(k, Decimal("5652"), 30, 10, date(2026, 6, 30))
    assert wynik.kwota("podstawa_czesci").wartosc == Decimal("3768.00")


# Składki za miesiąc (S-01 do S-24). Każdy wiersz ma własną funkcję, żeby błąd wskazywał wiersz tabeli.


def test_s01_grudzien_2026_pelna_podstawa_5652(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane())
    assert _kwota(wynik, "podstawa_er") == Decimal("5652.00")


def test_s01_grudzien_2026_pelna_skladki_i_razem(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane())
    assert _kwota(wynik, "emerytalna") == Decimal("1103.27")
    assert _kwota(wynik, "rentowa") == Decimal("452.16")
    assert _kwota(wynik, "chorobowa") == Decimal("138.47")
    assert _kwota(wynik, "wypadkowa") == Decimal("94.39")
    assert _kwota(wynik, "razem") == Decimal("1788.29")


def test_s02_styczen_2027_pelna_6019_80(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(miesiac=STYCZEN_2027), STYCZEN_2027)
    assert _kwota(wynik, "podstawa_er") == Decimal("6019.80")
    assert _kwota(wynik, "emerytalna") == Decimal("1175.06")
    assert _kwota(wynik, "rentowa") == Decimal("481.58")
    assert _kwota(wynik, "chorobowa") == Decimal("147.49")
    assert _kwota(wynik, "wypadkowa") == Decimal("100.53")
    assert _kwota(wynik, "razem") == Decimal("1904.66")


def test_s03_grudzien_2026_preferencyjna_1441_80(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(RodzajPodstawy.PREFERENCYJNA))
    assert _kwota(wynik, "podstawa_er") == Decimal("1441.80")
    assert _kwota(wynik, "emerytalna") == Decimal("281.44")
    assert _kwota(wynik, "rentowa") == Decimal("115.34")
    assert _kwota(wynik, "chorobowa") == Decimal("35.32")
    assert _kwota(wynik, "wypadkowa") == Decimal("24.08")
    assert _kwota(wynik, "razem") == Decimal("456.18")


def test_s04_styczen_2027_preferencyjna_1485_00(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(RodzajPodstawy.PREFERENCYJNA, STYCZEN_2027), STYCZEN_2027)
    assert _kwota(wynik, "podstawa_er") == Decimal("1485.00")
    assert _kwota(wynik, "emerytalna") == Decimal("289.87")
    assert _kwota(wynik, "rentowa") == Decimal("118.80")
    assert _kwota(wynik, "chorobowa") == Decimal("36.38")
    assert _kwota(wynik, "wypadkowa") == Decimal("24.80")
    assert _kwota(wynik, "razem") == Decimal("469.85")


def test_s05_styczen_2025_pelna_5203_80(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(miesiac=Okres.miesiac(2025, 1)), Okres.miesiac(2025, 1))
    assert _kwota(wynik, "podstawa_er") == Decimal("5203.80")
    assert _kwota(wynik, "emerytalna") == Decimal("1015.78")
    assert _kwota(wynik, "rentowa") == Decimal("416.30")
    assert _kwota(wynik, "chorobowa") == Decimal("127.49")
    assert _kwota(wynik, "wypadkowa") == Decimal("86.90")
    assert _kwota(wynik, "razem") == Decimal("1646.47")


def test_s06_pazdziernik_2026_limit_roczny_zadeklarowana_30000(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(miesiac=Okres.miesiac(2026, 10), zadeklarowana="30000", narastanie="270000")
    wynik = _skladki(przepisy, dane, Okres.miesiac(2026, 10))
    assert _kwota(wynik, "podstawa_er_do_limitu") == Decimal("12600.00")
    assert _kwota(wynik, "emerytalna") == Decimal("2459.52")
    assert _kwota(wynik, "rentowa") == Decimal("1008.00")
    assert _kwota(wynik, "chorobowa") == Decimal("576.98")
    assert _kwota(wynik, "wypadkowa") == Decimal("501.00")
    assert _kwota(wynik, "razem") == Decimal("4545.50")


def test_s07_styczen_2026_17_dni_z_31(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(miesiac=Okres.miesiac(2026, 1), dni=17)
    wynik = _skladki(przepisy, dane, Okres.miesiac(2026, 1))
    assert _kwota(wynik, "najnizsza_podstawa") == Decimal("3099.48")


def test_s08_styczen_2026_10_dni_z_31(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(miesiac=Okres.miesiac(2026, 1), dni=10)
    wynik = _skladki(przepisy, dane, Okres.miesiac(2026, 1))
    assert _kwota(wynik, "najnizsza_podstawa") == Decimal("1823.23")


def test_s09_czerwiec_2026_20_z_30_po_niezdolnosci(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(miesiac=Okres.miesiac(2026, 6), dni=30, niezdolnosci=10)
    wynik = _skladki(przepisy, dane, Okres.miesiac(2026, 6))
    assert _kwota(wynik, "najnizsza_podstawa") == Decimal("3768.00")


def test_s10_zwolniony_bez_zmniejszenia_i_bez_zadeklarowanej(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(miesiac=Okres.miesiac(2026, 1), dni=17, zadeklarowana="7000", zwolniony=True)
    wynik = _skladki(przepisy, dane, Okres.miesiac(2026, 1))
    assert _kwota(wynik, "najnizsza_podstawa") == Decimal("5652.00")


def test_s11_zadeklarowana_5651_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _skladki(przepisy, _dane(zadeklarowana="5651.00"))
    assert blad.value.kod == "zus.podstawa_ponizej_minimum"
    assert blad.value.pole == "podstawa_zadeklarowana"


def test_s11_zadeklarowana_5652_przyjeta(przepisy: ZbiorPrzepisow) -> None:
    assert _kwota(_skladki(przepisy, _dane(zadeklarowana="5652.00")), "podstawa_er") == Decimal("5652.00")


def test_s11_zadeklarowana_5653_przyjeta(przepisy: ZbiorPrzepisow) -> None:
    assert _kwota(_skladki(przepisy, _dane(zadeklarowana="5653.00")), "podstawa_er") == Decimal("5653.00")


def test_s12_mzp_styczen_2027_10_z_31_dni(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(RodzajPodstawy.MZP, STYCZEN_2027, dni=10, mzp="2465.76")
    wynik = _skladki(przepisy, dane, STYCZEN_2027)
    assert _kwota(wynik, "najnizsza_podstawa") == Decimal("795.41")


def test_s13_mzp_bez_podstawy_na_rok_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _skladki(przepisy, _dane(RodzajPodstawy.MZP, STYCZEN_2027, mzp=None), STYCZEN_2027)
    assert blad.value.kod == "zus.brak_podstawy_mzp"


def test_s14_mzp_zadeklarowana_3000_bez_zmniejszenia(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(RodzajPodstawy.MZP, STYCZEN_2027, mzp="2465.76", zadeklarowana="3000.00")
    assert _kwota(_skladki(przepisy, dane, STYCZEN_2027), "podstawa_er") == Decimal("3000.00")


def test_s15_przed_przekroczeniem_282599_podstawa_5652(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(narastanie="276947"))
    assert _kwota(wynik, "podstawa_er_do_limitu") == Decimal("5652.00")


def test_s15_dokladnie_do_limitu_282600_podstawa_5652(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(narastanie="276948"))
    assert _kwota(wynik, "podstawa_er_do_limitu") == Decimal("5652.00")


def test_s15_282601_przekracza_podstawa_5651(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(narastanie="276949"))
    assert _kwota(wynik, "podstawa_er_do_limitu") == Decimal("5651.00")


def test_s16_chorobowa_23549_bez_limitu(przepisy: ZbiorPrzepisow) -> None:
    assert _kwota(_skladki(przepisy, _dane(zadeklarowana="23549.00")), "podstawa_chorobowa") == Decimal("23549.00")


def test_s16_chorobowa_23550_na_granicy(przepisy: ZbiorPrzepisow) -> None:
    assert _kwota(_skladki(przepisy, _dane(zadeklarowana="23550.00")), "podstawa_chorobowa") == Decimal("23550.00")


def test_s16_chorobowa_23551_ograniczona_do_23550(przepisy: ZbiorPrzepisow) -> None:
    assert _kwota(_skladki(przepisy, _dane(zadeklarowana="23551.00")), "podstawa_chorobowa") == Decimal("23550.00")


def test_s17_grudzien_2026_limit_chorobowej_23550(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(zadeklarowana="30000"))
    assert _kwota(wynik, "limit_chorobowej") == Decimal("23550.00")


def test_s17_styczen_2027_limit_chorobowej_25082_50(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(miesiac=STYCZEN_2027, zadeklarowana="30000"), STYCZEN_2027)
    assert _kwota(wynik, "limit_chorobowej") == Decimal("25082.50")


def test_s18_bez_er_same_zera(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(er=False, chorobowe=False, wypadkowe=False))
    assert _kwota(wynik, "razem") == Decimal("0")


def test_s19_bez_chorobowego_razem_1649_82(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(chorobowe=False))
    assert _kwota(wynik, "razem") == Decimal("1649.82")


def test_s20_osoba_wspolpracujaca_finansuje_prowadzacy(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(tytul=RodzajTytulu.OSOBA_WSPOLPRACUJACA))
    assert wynik.ustalenie("finansuje").wartosc == "prowadzacy_dzialalnosc"
    assert _kwota(wynik, "razem") == Decimal("1788.29")


def test_s21_jedyny_wspolnik_spolki_zoo_kwoty_jak_s01(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(tytul=RodzajTytulu.WSPOLNIK_JEDNOOSOBOWEJ_ZOO))
    assert _kwota(wynik, "razem") == Decimal("1788.29")


def test_s22_wspolnik_spolki_cywilnej_kwoty_jak_s01(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(tytul=RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ))
    assert _kwota(wynik, "razem") == Decimal("1788.29")


def test_s23_wczesniej_290000_wolne_zero_e_i_r_zero(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(narastanie="290000"))
    assert _kwota(wynik, "emerytalna") == Decimal("0.00")
    assert _kwota(wynik, "rentowa") == Decimal("0.00")


def test_s23_wczesniej_290000_chorobowa_i_wypadkowa_bez_zmian(przepisy: ZbiorPrzepisow) -> None:
    wynik = _skladki(przepisy, _dane(narastanie="290000"))
    assert _kwota(wynik, "chorobowa") == Decimal("138.47")
    assert _kwota(wynik, "wypadkowa") == Decimal("94.39")


def test_s24_mzp_styczen_2027_2465_76_razem_780_17(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane(RodzajPodstawy.MZP, STYCZEN_2027, mzp="2465.76")
    wynik = _skladki(przepisy, dane, STYCZEN_2027)
    assert _kwota(wynik, "emerytalna") == Decimal("481.32")
    assert _kwota(wynik, "rentowa") == Decimal("197.26")
    assert _kwota(wynik, "chorobowa") == Decimal("60.41")
    assert _kwota(wynik, "wypadkowa") == Decimal("41.18")
    assert _kwota(wynik, "razem") == Decimal("780.17")


def test_skladki_miesiaca_bez_obu_albo_z_obu_to_blad() -> None:
    with pytest.raises(ValueError):
        SkladkiMiesiaca(GRUDZIEN_2026, None, None)
    with pytest.raises(ValueError):
        SkladkiMiesiaca(GRUDZIEN_2026, object(), Decimal("10.00"))


def test_skladki_miesiaca_sama_kwota_reczna_jest_poprawna() -> None:
    wpis = SkladkiMiesiaca(GRUDZIEN_2026, None, Decimal("10.00"))
    assert wpis.reczna == Decimal("10.00")
