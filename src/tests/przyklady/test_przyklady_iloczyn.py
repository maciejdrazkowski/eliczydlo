"""`iloczyn` w kalkulatorze mnoży wszystkie źródła, jak `Rachunek.iloczyn` w silniku.

Wynik policzony ręcznie: 1200,00 × 0,23 × 30 = 8280,00.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from przyklady.format import KATALOG_WZORCOW, FaktPrzykladu, KrokRachunku, Oczekiwane, Przyklad, wczytaj_modul
from przyklady.kalkulator import sprawdz_rachunek


def _wzorzec() -> Przyklad:
    return next(p for p in wczytaj_modul("pit", (KATALOG_WZORCOW,)) if p.id == "pit/termin_zaliczki_miesiecznej/001")


def _fakt(id: str, wartosc: str) -> FaktPrzykladu:
    return FaktPrzykladu(
        id=id, klucz=f"pit.{id}", wartosc=Decimal(wartosc), dzien=None, czesc=None, podstawy=()
    )


def _przyklad(z: tuple[str, ...], fakty: tuple[FaktPrzykladu, ...], wynik: str) -> Przyklad:
    krok = KrokRachunku(krok="iloczyn", dzialanie="iloczyn", z=z, wynik=Decimal(wynik), podstawy=())
    return replace(
        _wzorzec(),
        rachunek=(krok,),
        fakty=fakty,
        dane={},
        brak=(),
        pominiete=(),
        dni_wolne=(),
        oczekiwane=Oczekiwane(kwoty=(), ustalenia=(), odmowa=None),
        sprawdzenie=None,
        uzgodnienie=None,
    )


_TRZY_FAKTY = (_fakt("kwota", "1200.00"), _fakt("stawka", "0.23"), _fakt("dni", "30"))


def test_iloczyn_trzech_zrodel_mnozy_wszystkie() -> None:
    p = _przyklad(("fakt.kwota", "fakt.stawka", "fakt.dni"), _TRZY_FAKTY, "8280.00")
    assert sprawdz_rachunek(p) == ()


def test_iloczyn_trzech_zrodel_z_blednym_wynikiem_jest_bledem() -> None:
    # Komunikat pokazuje wynik z nadmiarową skalą Decimal, więc porównujemy wartość liczbową, nie napis.
    p = _przyklad(("fakt.kwota", "fakt.stawka", "fakt.dni"), _TRZY_FAKTY, "8279.00")
    bledy = sprawdz_rachunek(p)
    assert bledy and "zapisano 8279.00" in bledy[0]
    assert "8280" in bledy[0]


def test_iloczyn_dwoch_zrodel_jak_dawniej() -> None:
    fakty = (_fakt("a", "3"), _fakt("b", "4"))
    assert sprawdz_rachunek(_przyklad(("fakt.a", "fakt.b"), fakty, "12")) == ()


def test_iloczyn_z_jednym_zrodlem_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_przyklad(("fakt.kwota",), _TRZY_FAKTY, "1200.00"))
    assert bledy and "iloczyn: oczekiwano co najmniej 2 źródeł, jest 1" in bledy[0]


def test_iloczyn_bez_zrodel_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_przyklad((), (), "0"))
    assert bledy and "oczekiwano co najmniej 2 źródeł, jest 0" in bledy[0]
