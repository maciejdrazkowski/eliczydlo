"""Kwalifikacja składnika (N03-2-13): wartości z przykładów kwalifikacja 001 do 022 w moduly/N03-kpir-srodki-2z3."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir.dane_srodki import DaneKwalifikacji, RodzajMajatku, SposobPowstania, WyborDoProgu
from eliczydlo.moduly.kpir.reguly_srodki_kwalifikacja import WYBOR_KWALIFIKACJI
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _dane(
    *,
    rodzaj: RodzajMajatku = RodzajMajatku.RZECZ,
    wartosc: str = "9999.00",
    okres: int = 36,
    przyjecie: date = date(2026, 3, 10),
    wprowadzenie: date | None = None,
    wybor: WyborDoProgu | None = WyborDoProgu.KOSZT_OD_RAZU,
    sposob: SposobPowstania | None = None,
    nabyte: bool | None = None,
    na_dzialalnosc: bool = True,
) -> DaneKwalifikacji:
    return DaneKwalifikacji(
        rodzaj=rodzaj,
        sposob_powstania_firmy=sposob,
        wartosc_poczatkowa=Decimal(wartosc),
        okres_uzywania_miesiecy=okres,
        na_dzialalnosc=na_dzialalnosc,
        nabyte_od_innego=nabyte,
        data_przyjecia=przyjecie,
        data_wprowadzenia=wprowadzenie,
        wybor_do_progu=wybor,
    )


def _kwalifikuj(dane: DaneKwalifikacji, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    return policz(WYBOR_KWALIFIKACJI, dane, cechy=cechy, na_dzien=dane.data_przyjecia, przepisy=PRZEPISY)


def test_kwalifikacja_001_ponizej_progu_koszt_od_razu_z_miesiacem_kosztu() -> None:
    o = _kwalifikuj(_dane())
    assert o.ustalenie("tryb").wartosc == "koszt_od_razu"
    assert o.ustalenie("do_progu").wartosc is True
    assert o.ustalenie("miesiac_kosztu").wartosc == date(2026, 3, 1)
    assert o.ustalenie("najpozniejsze_wprowadzenie").wartosc == date(2026, 3, 31)


def test_kwalifikacja_002_rowno_progowi_jest_w_progu() -> None:
    o = _kwalifikuj(_dane(wartosc="10000.00"))
    assert o.ustalenie("tryb").wartosc == "koszt_od_razu"
    assert o.ustalenie("do_progu").wartosc is True


def test_kwalifikacja_003_ponad_prog_amortyzacja_bez_ujawnienia_w_ostatnim_dniu() -> None:
    o = _kwalifikuj(_dane(wartosc="10001.00", wprowadzenie=date(2026, 3, 31)))
    assert o.ustalenie("tryb").wartosc == "amortyzacja"
    assert o.ustalenie("do_progu").wartosc is False
    assert o.ustalenie("ujawnienie").wartosc is False


def test_kwalifikacja_004_ewidencja_wprowadzona_w_kwietniu_to_ujawnienie() -> None:
    o = _kwalifikuj(_dane(wartosc="10000.00", wybor=WyborDoProgu.EWIDENCJA, wprowadzenie=date(2026, 4, 1)))
    assert o.ustalenie("tryb").wartosc == "amortyzacja"
    assert o.ustalenie("ujawnienie").wartosc is True


def test_kwalifikacja_005_dwanascie_miesiecy_nie_jest_ponad_rok_koszt_do_roku() -> None:
    o = _kwalifikuj(_dane(wartosc="15000.00", okres=12))
    assert o.ustalenie("tryb").wartosc == "koszt_do_roku"
    assert o.ustalenie("ponad_rok").wartosc is False
    with pytest.raises(KeyError):
        o.ustalenie("miesiac_kosztu")


def test_kwalifikacja_006_trzynascie_miesiecy_to_amortyzacja() -> None:
    o = _kwalifikuj(_dane(wartosc="15000.00", okres=13, wprowadzenie=date(2026, 3, 30)))
    assert o.ustalenie("tryb").wartosc == "amortyzacja"
    assert o.ustalenie("ujawnienie").wartosc is False


def test_kwalifikacja_007_jedenascie_miesiecy_koszt_do_roku() -> None:
    o = _kwalifikuj(_dane(wartosc="15000.00", okres=11))
    assert o.ustalenie("tryb").wartosc == "koszt_do_roku"


def test_kwalifikacja_008_grunt_bez_amortyzacji() -> None:
    o = _kwalifikuj(_dane(rodzaj=RodzajMajatku.GRUNT, wartosc="200000.00", wybor=None))
    assert o.ustalenie("tryb").wartosc == "bez_amortyzacji"


def test_kwalifikacja_011_wartosc_firmy_przyjeta_31_12_2026_podlega_amortyzacji() -> None:
    o = _kwalifikuj(
        _dane(
            rodzaj=RodzajMajatku.WARTOSC_FIRMY,
            sposob=SposobPowstania.ODPLATNE_KORZYSTANIE_ODPISY_KORZYSTAJACEGO,
            wartosc="50000.00",
            przyjecie=date(2026, 12, 31),
            wybor=None,
        )
    )
    assert o.ustalenie("tryb").wartosc == "amortyzacja"


def test_kwalifikacja_012_ta_sama_wartosc_firmy_przyjeta_1_01_2027_bez_amortyzacji() -> None:
    o = _kwalifikuj(
        _dane(
            rodzaj=RodzajMajatku.WARTOSC_FIRMY,
            sposob=SposobPowstania.ODPLATNE_KORZYSTANIE_ODPISY_KORZYSTAJACEGO,
            wartosc="50000.00",
            przyjecie=date(2027, 1, 1),
            wybor=None,
        )
    )
    assert o.ustalenie("tryb").wartosc == "bez_amortyzacji"


def test_kwalifikacja_013_skladnik_prywatny_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _kwalifikuj(_dane(na_dzialalnosc=False))
    assert wyjatek.value.kod == "kpir.skladnik_prywatny"


def test_kwalifikacja_014_prawo_wlasne_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _kwalifikuj(_dane(rodzaj=RodzajMajatku.PRAWO, nabyte=None))
    assert wyjatek.value.kod == "kpir.wnip_wlasne"


def test_kwalifikacja_015_prog_bez_wyboru_to_odmowa_z_polem() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _kwalifikuj(_dane(wartosc="5000.00", wybor=None))
    assert wyjatek.value.kod == "kpir.brak_wyboru_do_progu"
    assert wyjatek.value.pole == "wybor_do_progu"


def test_kwalifikacja_016_spolka_zoo_liczy_wedlug_cit() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _kwalifikuj(_dane(), cechy=SPOLKA_ZOO)
    assert wyjatek.value.kod == "kpir.spolka_cit"


def test_kwalifikacja_017_najstarszy_dzien_brzmienia_liczy_sie() -> None:
    o = _kwalifikuj(_dane(wartosc="20000.00", okres=24, przyjecie=date(2025, 1, 9), wybor=None))
    assert o.ustalenie("tryb").wartosc == "amortyzacja"
    assert o.ustalenie("najpozniejsze_wprowadzenie").wartosc == date(2025, 1, 31)


def test_kwalifikacja_019_wartosc_firmy_bez_sposobu_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _kwalifikuj(_dane(rodzaj=RodzajMajatku.WARTOSC_FIRMY, wartosc="50000.00", wybor=None))
    assert wyjatek.value.kod == "kpir.brak_sposobu_firmy"
    assert wyjatek.value.pole == "sposob_powstania_firmy"


def test_kwalifikacja_020_dzien_przed_najstarszym_brak_reguly() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _kwalifikuj(_dane(wartosc="20000.00", okres=24, przyjecie=date(2025, 1, 8), wybor=None))
    assert wyjatek.value.kod == "przepisy.brak_reguly"


def test_kwalifikacja_021_dwanascie_miesiecy_koszt_od_razu_bez_miesiaca_kosztu() -> None:
    o = _kwalifikuj(_dane(okres=12))
    assert o.ustalenie("tryb").wartosc == "koszt_od_razu"
    assert o.ustalenie("ponad_rok").wartosc is False
    with pytest.raises(KeyError):
        o.ustalenie("miesiac_kosztu")


def test_kwalifikacja_022_trzynascie_miesiecy_koszt_od_razu_z_miesiacem_kosztu() -> None:
    o = _kwalifikuj(_dane(okres=13))
    assert o.ustalenie("tryb").wartosc == "koszt_od_razu"
    assert o.ustalenie("miesiac_kosztu").wartosc == date(2026, 3, 1)
