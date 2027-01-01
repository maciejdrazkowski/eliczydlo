"""Okresy przepisów: `obowiazuje` przy wprowadzeniu i przy przepisie, plus wartości przez okres."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

_OKRES_WPROWADZONY = b"""
[[okres]]
klucz = "rdzen.okres_testowy"
nazwa = "Okres testowy"

[[okres.wersja]]
od = 2027-01-01
od_rodzaj = "wprowadzony"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 1" }
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 1" }]
"""

_OKRES_PRZEPIS = _OKRES_WPROWADZONY.replace(b'"wprowadzony"', b'"przepis"')

_DWA_OKNA_Z_DZIURA = b"""
[[fakt]]
klucz = "rdzen.stawka_testowa"
nazwa = "Stawka testowa"
jednostka = "ULAMEK"
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"

[[fakt.wersja]]
od = 2026-01-01
do = 2026-06-30
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 1" }
koniec = "nastepna_wartosc"
wartosc = "0.10"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 1" }]

[[fakt.wersja]]
od = 2026-08-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 2" }
wartosc = "0.20"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 2" }]
"""


def test_okres_wprowadzony_od_2027_nie_obowiazuje_31_12_2026(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_OKRES_WPROWADZONY)
    stosowanie = wczytaj(tmp_path).obowiazuje("rdzen.okres_testowy", date(2026, 12, 31))
    assert stosowanie.obowiazuje is False


def test_okres_przepis_od_2027_daje_odmowe_31_12_2026(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_OKRES_PRZEPIS)
    with pytest.raises(Odmowa) as blad:
        wczytaj(tmp_path).obowiazuje("rdzen.okres_testowy", date(2026, 12, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_wartosci_przez_dwa_lata_daja_dwa_okna() -> None:
    wartosci = wczytaj().wartosci(
        "rdzen.minimalne_wynagrodzenie", Okres(od=date(2026, 12, 31), do=date(2027, 1, 1))
    )
    assert [w.wartosc for w in wartosci] == [Decimal("4806"), Decimal("4950")]
    assert [w.okno.od for w in wartosci] == [date(2026, 1, 1), date(2027, 1, 1)]


def test_dziura_w_okresie_to_odmowa(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_DWA_OKNA_Z_DZIURA)
    with pytest.raises(Odmowa) as blad:
        wczytaj(tmp_path).wartosci(
            "rdzen.stawka_testowa", Okres(od=date(2026, 1, 1), do=date(2026, 12, 31))
        )
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_nieznany_klucz_to_keyerror() -> None:
    with pytest.raises(KeyError):
        wczytaj().wartosc("pit.nie_ma_takiego", date(2026, 1, 1))


def test_klucz_okresu_w_wartosc_to_keyerror(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_OKRES_WPROWADZONY)
    with pytest.raises(KeyError):
        wczytaj(tmp_path).wartosc("rdzen.okres_testowy", date(2027, 6, 1))


def test_plik_czyta_sie_przy_pierwszym_kluczu_nie_przy_wczytaniu(tmp_path: Path) -> None:
    zbior = wczytaj(tmp_path)
    (tmp_path / "rdzen.toml").write_bytes(_DWA_OKNA_Z_DZIURA)
    wartosc = zbior.wartosc("rdzen.stawka_testowa", date(2026, 3, 1))
    assert wartosc.wartosc == Decimal("0.10")
