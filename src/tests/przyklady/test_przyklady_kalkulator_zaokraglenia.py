"""Kalkulator: zaokrąglenia z przepisów, `suma` z jednym źródłem i pole odmowy wskazujące element listy.

Przykład składa się w pamięci na wzorcu, a wartości oczekiwane są napisane z opisu reguł.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal

import pytest

from przyklady.format import (
    KATALOG_WZORCOW,
    FaktPrzykladu,
    KrokRachunku,
    Oczekiwane,
    OdmowaPrzykladu,
    Przyklad,
    WartoscDanej,
    wczytaj_modul,
)
from przyklady.kalkulator import sprawdz_rachunek


def _wzorzec() -> Przyklad:
    return next(p for p in wczytaj_modul("pit", (KATALOG_WZORCOW,)) if p.id == "pit/termin_zaliczki_miesiecznej/001")


def _przyklad(
    rachunek: tuple[KrokRachunku, ...],
    fakty: tuple[FaktPrzykladu, ...] = (),
    kwoty: tuple[tuple[str, Decimal], ...] = (),
    dane: Mapping[str, WartoscDanej] | None = None,
    odmowa: OdmowaPrzykladu | None = None,
) -> Przyklad:
    return replace(
        _wzorzec(),
        rachunek=rachunek,
        fakty=fakty,
        dane=dane or {},
        brak=(),
        pominiete=(),
        dni_wolne=(),
        oczekiwane=Oczekiwane(kwoty=kwoty, ustalenia=(), odmowa=odmowa),
        sprawdzenie=None,
        uzgodnienie=None,
    )


def _fakt(wartosc: str) -> FaktPrzykladu:
    return FaktPrzykladu(id="f", klucz="pit.testowy", wartosc=Decimal(wartosc), dzien=None, czesc=None, podstawy=())


def _zaokraglenie(rodzaj: str, wejscie: str, wynik: str) -> Przyklad:
    krok = KrokRachunku(krok="z", dzialanie=f"zaokraglij:{rodzaj}", z=("fakt.f",), wynik=Decimal(wynik), podstawy=())
    return _przyklad((krok,), fakty=(_fakt(wejscie),), kwoty=(("z", Decimal(wynik)),))


@pytest.mark.parametrize(
    ("rodzaj", "wejscie", "wynik"),
    [
        # Połowa grosza idzie w górę od zera, a poniżej połowy zostaje w dół.
        ("GROSZ_OD_POLOWY", "0.004999", "0.00"),
        ("GROSZ_OD_POLOWY", "0.005", "0.01"),
        ("GROSZ_OD_POLOWY", "-0.005", "-0.01"),
        ("GROSZ_OD_POLOWY", "2.675", "2.68"),
        ("GROSZ_W_GORE", "1.001", "1.01"),
        ("PROCENT_W_GORE", "0.1201", "0.13"),
        ("DZIESIEC_GROSZY_W_DOL", "1.29", "1.20"),
        ("TYSIAC_ZL_OD_POLOWY", "1499.99", "1000"),
        ("TYSIAC_ZL_OD_POLOWY", "1500", "2000"),
        ("SETNA_PROCENTA_OD_POLOWY", "0.12345", "0.1235"),
        ("JEDNOSC_OD_POLOWY", "2.5", "3"),
        ("ZLOTY_OD_50_GR", "2.49", "2"),
    ],
)
def test_zaokraglenie_z_przepisu_zgadza_sie_z_opisem(rodzaj: str, wejscie: str, wynik: str) -> None:
    assert sprawdz_rachunek(_zaokraglenie(rodzaj, wejscie, wynik)) == ()


def test_zaokraglenie_od_polowy_grosza_odrzuca_wynik_o_grosz_za_maly() -> None:
    # Dla 0,005 poprawny wynik to 0,01, więc zapis 0,00 musi być błędem.
    bledy = sprawdz_rachunek(_zaokraglenie("GROSZ_OD_POLOWY", "0.005", "0.00"))
    assert bledy and "wyliczono 0.01, zapisano 0.00" in bledy[0]


def test_zaokraglenie_nieznane_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_zaokraglenie("NIEZNANE", "1", "1"))
    assert bledy and "zaokrąglenie NIEZNANE nie jest w kalkulatorze" in bledy[0]


def test_suma_z_jednym_zrodlem_jest_dozwolona() -> None:
    krok = KrokRachunku(krok="z", dzialanie="suma", z=("fakt.f",), wynik=Decimal("5.00"), podstawy=())
    assert sprawdz_rachunek(_przyklad((krok,), fakty=(_fakt("5.00"),), kwoty=(("z", Decimal("5.00")),))) == ()


def test_suma_wielu_zrodel_sumuje_wszystkie() -> None:
    krok = KrokRachunku(krok="z", dzialanie="suma", z=("fakt.a", "fakt.b"), wynik=Decimal("4.50"), podstawy=())
    fakty = (
        FaktPrzykladu(id="a", klucz="pit.a", wartosc=Decimal("1.20"), dzien=None, czesc=None, podstawy=()),
        FaktPrzykladu(id="b", klucz="pit.b", wartosc=Decimal("3.30"), dzien=None, czesc=None, podstawy=()),
    )
    assert sprawdz_rachunek(_przyklad((krok,), fakty=fakty, kwoty=(("z", Decimal("4.50")),))) == ()


def test_suma_bez_zrodel_jest_bledem() -> None:
    krok = KrokRachunku(krok="z", dzialanie="suma", z=(), wynik=Decimal("0"), podstawy=())
    bledy = sprawdz_rachunek(_przyklad((krok,)))
    assert bledy and "suma: brak źródeł" in bledy[0]


_KOSZTY = ({"rodzaj": "materialy"}, {"rodzaj": "uslugi"})


@pytest.mark.parametrize(("pole", "zgodne"), [("koszty.0.rodzaj", True), ("koszty.1.rodzaj", True), ("koszty.2.rodzaj", False), ("koszty.0.brak", False)])
def test_pole_odmowy_moze_wskazywac_element_listy(pole: str, zgodne: bool) -> None:
    odmowa = OdmowaPrzykladu(kod="kod.x", pole=pole, z=(), podstawy=())
    bledy = sprawdz_rachunek(_przyklad((), dane={"koszty": _KOSZTY}, odmowa=odmowa))
    assert (bledy == ()) is zgodne
    if not zgodne:
        assert bledy and f"odmowa.pole: {pole}" in bledy[0]
