"""Składka roczna właściciela: przykłady Y z opisu kroku N07-3-6 i usługa dla doradcy.

Oczekiwane wyniki są przepisane z opisu, nie liczone kodem, który testujemy.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.zus.dane_zdrowotna import (
    DaneKwotowe,
    DaneRoczneDochodowe,
    DaneRoczneRyczaltu,
    MiesiacDochodu,
    PrzychodyRyczaltu,
)
from eliczydlo.moduly.zus.reguly_zdrowotna_rok import ZDROWOTNA_ROK, ZDROWOTNA_ROK_RYCZALT
from eliczydlo.moduly.zus.usluga import zdrowotna_od_danych, zdrowotna_wspolnika_roku
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _rok(rok: int, przychody: str, koszty: str = "0", skladki: str = "0") -> MiesiacDochodu:
    # Jedna pozycja na cały rok, jak w przykładach Y, z sumami roku.
    return MiesiacDochodu(
        miesiac=Okres.rok(rok),
        przychody=Decimal(przychody),
        koszty=Decimal(koszty),
        roznica_remanentu=Decimal(0),
        przychody_zbycia=Decimal(0),
        koszty_zbycia=Decimal(0),
        odpisy_sprzed_2022=Decimal(0),
        przychody_zawieszenia=Decimal(0),
        koszty_zawieszenia=Decimal(0),
        przychody_bez_podatku=Decimal(0),
        koszty_bez_podatku=Decimal(0),
        inne_przychody=Decimal(0),
        inne_koszty=Decimal(0),
        skladki=Decimal(skladki),
        zwolniony=False,
    )


def _zbycie(
    rok: int, przychody: str, koszty: str, zbycie_przychody: str, zbycie_koszty: str, odpisy: str
) -> MiesiacDochodu:
    # Zbycie środków trwałych w rocznym rozliczeniu, z odpisami sprzed 2022 r. (art. 81 ust. 2ze).
    return MiesiacDochodu(
        miesiac=Okres.rok(rok),
        przychody=Decimal(przychody),
        koszty=Decimal(koszty),
        roznica_remanentu=Decimal(0),
        przychody_zbycia=Decimal(zbycie_przychody),
        koszty_zbycia=Decimal(zbycie_koszty),
        odpisy_sprzed_2022=Decimal(odpisy),
        przychody_zawieszenia=Decimal(0),
        koszty_zawieszenia=Decimal(0),
        przychody_bez_podatku=Decimal(0),
        koszty_bez_podatku=Decimal(0),
        inne_przychody=Decimal(0),
        inne_koszty=Decimal(0),
        skladki=Decimal(0),
        zwolniony=False,
    )


def _dochodowe(
    rok: int,
    miesiace: tuple[MiesiacDochodu, ...],
    miesiace_podlegania: int,
    *,
    uwzglednij_zbycie: bool = False,
    limit_podatku: str | None = None,
) -> DaneRoczneDochodowe:
    return DaneRoczneDochodowe(
        rok=Okres.rok(rok),
        miesiace=miesiace,
        miesiace_podlegania=miesiace_podlegania,
        uwzglednij_zbycie=uwzglednij_zbycie,
        limit_podatku=None if limit_podatku is None else Decimal(limit_podatku),
    )


def _ryczalt(rok: int, przychody: str, miesiace_podlegania: int) -> DaneRoczneRyczaltu:
    # Wyłączenia zerowe, bo przykłady Y nie mają zbycia, zawieszenia ani składek w przychodach.
    return DaneRoczneRyczaltu(
        rok=Okres.rok(rok),
        przychody=PrzychodyRyczaltu(
            przychody=Decimal(przychody),
            zbycie=Decimal(0),
            zawieszenie=Decimal(0),
            miesiace_zwolnione=Decimal(0),
            bez_podatku=Decimal(0),
            skladki=Decimal(0),
        ),
        miesiace_podlegania=miesiace_podlegania,
    )


def _wynik(ob: Obliczenie) -> tuple[Decimal, Decimal]:
    return ob.kwota("podstawa_roczna").wartosc, ob.kwota("skladka_roczna").wartosc


@pytest.mark.parametrize(
    ("dane", "cechy", "podstawa", "skladka"),
    [
        pytest.param(_dochodowe(2026, (_rok(2026, "200000", "70000", "10000"),), 12), SKALA, "120000.00", "10800.00", id="Y01"),
        pytest.param(_dochodowe(2026, (_rok(2026, "200000", "70000", "10000"),), 12), LINIOWY, "120000.00", "5880.00", id="Y02"),
        pytest.param(_dochodowe(2026, (_rok(2026, "100000"),), 12), LINIOWY, "100000.00", "5190.48", id="Y03"),
        pytest.param(_dochodowe(2026, (_rok(2026, "20000"),), 7), LINIOWY, "33642.00", "3027.78", id="Y04"),
        pytest.param(_dochodowe(2025, (_rok(2025, "10000"),), 12), SKALA, "41994.00", "3779.46", id="Y05"),
        pytest.param(_dochodowe(2027, (_rok(2027, "10000"),), 12), SKALA, "59400.00", "5346.00", id="Y06"),
        pytest.param(
            _dochodowe(2026, (_rok(2026, "200000", "70000", "10000"),), 12, limit_podatku="9000"),
            SKALA,
            "120000.00",
            "9000.00",
            id="Y09",
        ),
        pytest.param(_dochodowe(2026, (), 0), SKALA, "0.00", "0.00", id="Y18"),
        pytest.param(_dochodowe(2026, (), 0), LINIOWY, "0.00", "0.00", id="Y22"),
    ],
)
def test_przyklad_y_skala_i_liniowy(
    dane: DaneRoczneDochodowe, cechy: Cechy, podstawa: str, skladka: str
) -> None:
    ob = policz(ZDROWOTNA_ROK, dane, cechy=cechy, na_dzien=date(dane.rok.od.year, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal(podstawa), Decimal(skladka))


@pytest.mark.parametrize(
    ("dane", "podstawa", "skladka"),
    [
        pytest.param(_ryczalt(2026, "60000", 12), "66446.21", "5980.16", id="Y10"),
        pytest.param(_ryczalt(2026, "60001", 12), "110743.68", "9966.93", id="Y11"),
        pytest.param(_ryczalt(2026, "61000", 11), "101515.04", "9136.35", id="Y12"),
        pytest.param(_ryczalt(2026, "300001", 12), "199338.62", "17940.48", id="Y13"),
        pytest.param(_ryczalt(2025, "40000", 12), "61554.10", "5539.87", id="Y14"),
    ],
)
def test_przyklad_y_ryczalt(dane: DaneRoczneRyczaltu, podstawa: str, skladka: str) -> None:
    ob = policz(ZDROWOTNA_ROK_RYCZALT, dane, cechy=RYCZALT, na_dzien=date(dane.rok.od.year, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal(podstawa), Decimal(skladka))


def test_y07_zbycie_doliczone_do_dochodu() -> None:
    dane = _dochodowe(2026, (_zbycie(2026, "220000", "75000", "20000", "5000", "0"),), 12, uwzglednij_zbycie=True)
    ob = policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal("135000.00"), Decimal("12150.00"))


def test_y08_zbycie_bez_doliczenia_nie_wchodzi() -> None:
    dane = _dochodowe(2026, (_zbycie(2026, "220000", "75000", "20000", "5000", "0"),), 12, uwzglednij_zbycie=False)
    ob = policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal("120000.00"), Decimal("10800.00"))


def test_y19_zbycie_bez_doliczenia_w_roku_2025() -> None:
    dane = _dochodowe(2025, (_zbycie(2025, "150000", "60000", "50000", "20000", "0"),), 12)
    ob = policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2025, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal("60000.00"), Decimal("5400.00"))


def test_y20_odpisy_sprzed_2022_zmniejszaja_zbycie_doliczone() -> None:
    dane = _dochodowe(2026, (_zbycie(2026, "200000", "80000", "50000", "20000", "60000"),), 12, uwzglednij_zbycie=True)
    ob = policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal("60000.00"), Decimal("5400.00"))


def test_y21_jedna_pozycja_za_rok() -> None:
    dane = _dochodowe(2026, (_rok(2026, "120000", "40000", "20000"),), 12)
    ob = policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert _wynik(ob) == (Decimal("60000.00"), Decimal("5400.00"))


def test_y15_rok_przed_zakresem_reguly_to_odmowa() -> None:
    dane = _dochodowe(2024, (_rok(2024, "200000", "70000", "10000"),), 12)
    with pytest.raises(Odmowa) as blad:
        policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2024, 12, 31), przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_y16_ryczalt_w_rocznej_skali_to_odmowa() -> None:
    dane = _dochodowe(2026, (_rok(2026, "200000", "70000", "10000"),), 12)
    with pytest.raises(Odmowa) as blad:
        policz(ZDROWOTNA_ROK, dane, cechy=RYCZALT, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert blad.value.kod == "zus.zdrowotna_od_przychodu"


def test_y17_skala_w_rocznym_ryczalcie_to_odmowa() -> None:
    dane = _ryczalt(2026, "60000", 12)
    with pytest.raises(Odmowa) as blad:
        policz(ZDROWOTNA_ROK_RYCZALT, dane, cechy=SKALA, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert blad.value.kod == "zus.zdrowotna_od_dochodu"


def test_liniowy_z_limitem_to_blad_programu() -> None:
    dane = _dochodowe(2026, (_rok(2026, "200000", "70000", "10000"),), 12, limit_podatku="9000")
    with pytest.raises(ValueError):
        policz(ZDROWOTNA_ROK, dane, cechy=LINIOWY, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    # Firma w bazie jest spółką z o.o., więc test pokazuje, że usługa dla doradcy nie bierze cech z bazy.
    conn = baza_testowa(tmp_path / "zdrowotna_rok.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=SPOLKA_ZOO),),
    )
    yield replace(kontekst_testowy(conn), firma=firma, przepisy=PRZEPISY)
    conn.close()


def test_zdrowotna_od_danych_y01_taka_sama_jak_regula(k: Kontekst) -> None:
    dane = _dochodowe(2026, (_rok(2026, "200000", "70000", "10000"),), 12)
    z_uslugi = zdrowotna_od_danych(k, dane, cechy=SKALA, dzien=date(2026, 12, 31))
    z_reguly = policz(ZDROWOTNA_ROK, dane, cechy=SKALA, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert _wynik(z_uslugi) == _wynik(z_reguly) == (Decimal("120000.00"), Decimal("10800.00"))


def test_zdrowotna_od_danych_y10_przy_spolce_w_bazie(k: Kontekst) -> None:
    dane = _ryczalt(2026, "60000", 12)
    ob = zdrowotna_od_danych(k, dane, cechy=RYCZALT, dzien=date(2026, 12, 31))
    assert _wynik(ob) == (Decimal("66446.21"), Decimal("5980.16"))


def test_zdrowotna_od_danych_k04_spolka_zoo(k: Kontekst) -> None:
    dane = DaneKwotowe(Okres.miesiac(2026, 5), False, "")
    ob = zdrowotna_od_danych(k, dane, cechy=SPOLKA_ZOO, dzien=date(2026, 5, 1))
    assert ob.kwota("skladka_zdrowotna").wartosc == Decimal("830.58")


def test_zdrowotna_od_danych_k07_brak_przecietnego(k: Kontekst) -> None:
    dane = DaneKwotowe(Okres.miesiac(2027, 1), False, "")
    with pytest.raises(Odmowa) as blad:
        zdrowotna_od_danych(k, dane, cechy=SKALA, dzien=date(2027, 1, 1))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_y23_wspolnik_spolki_zoo_za_2026(k: Kontekst) -> None:
    # 12 × 830,58 zł, bo każdy miesiąc liczy się od przeciętnego wynagrodzenia bez udziału.
    ob = zdrowotna_wspolnika_roku(k, 2026)
    assert ob.kwota("skladka_roczna").wartosc == Decimal("9966.96")


def test_wspolnik_spolki_zoo_za_2027_brak_wartosci(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zdrowotna_wspolnika_roku(k, 2027)
    assert blad.value.kod == "przepisy.brak_wartosci"
