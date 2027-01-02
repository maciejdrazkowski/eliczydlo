"""Pełne składki roku dla doradcy (rok 2026 i 2027). Oczekiwane wartości z tabeli Y opisu kroku.

Zegar stoi na 2.01.2027. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.zus import usluga, usluga_pelny_zus
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pelny_zus.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def test_y01_rok_2026_bez_chorobowego(k: Kontekst) -> None:
    wynik = usluga_pelny_zus.pelny_zus_od_danych(k, 2026, z_chorobowym=False)
    # 1649,82 miesięcznie razem z FP i FS 138,47 miesięcznie, w dwunastu miesiącach.
    assert wynik.spoleczne == Decimal("19797.84")
    assert wynik.fundusz_pracy == Decimal("1661.64")


def test_y02_rok_2026_z_chorobowym(k: Kontekst) -> None:
    wynik = usluga_pelny_zus.pelny_zus_od_danych(k, 2026, z_chorobowym=True)
    assert wynik.spoleczne == Decimal("21459.48")
    assert wynik.fundusz_pracy == Decimal("1661.64")


def test_y01_rachunki_w_kolejnosci_miesiecy_skladki_i_fundusze(k: Kontekst) -> None:
    wynik = usluga_pelny_zus.pelny_zus_od_danych(k, 2026, z_chorobowym=False)
    # Dwadzieścia cztery rachunki: dla każdego miesiąca składki społeczne, a potem FP i FS.
    assert len(wynik.obliczenia) == 24
    assert wynik.obliczenia[0].regula == "zus.skladki_miesiaca:skladki_miesiaca"
    assert wynik.obliczenia[1].regula == "zus.fundusze_wlasciciela:fundusze_wlasciciela"


def test_y03_rok_2027_bez_wartosci_przepisu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_pelny_zus.pelny_zus_od_danych(k, 2027, z_chorobowym=False)
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_pelny_zus_jest_reeksportowany_przez_usluge() -> None:
    assert usluga.pelny_zus_od_danych is usluga_pelny_zus.pelny_zus_od_danych
