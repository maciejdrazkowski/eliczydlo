"""`mniejsza` i `wieksza` w kalkulatorze biorą najmniejszą albo największą z co najmniej dwóch źródeł.

Stawki są napisane z opisu: zastępcza stawka ryczałtu to najmniejsza albo największa z kilku. Wartości oczekiwane
wpisane ręcznie, nie przez funkcję, którą test sprawdza.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from przyklady.format import KATALOG_WZORCOW, FaktPrzykladu, KrokRachunku, Oczekiwane, Przyklad, wczytaj_modul
from przyklady.kalkulator import sprawdz_rachunek


def _wzorzec() -> Przyklad:
    return next(p for p in wczytaj_modul("pit", (KATALOG_WZORCOW,)) if p.id == "pit/termin_zaliczki_miesiecznej/001")


def _fakt(id: str, wartosc: str) -> FaktPrzykladu:
    return FaktPrzykladu(id=id, klucz=f"pit.{id}", wartosc=Decimal(wartosc), dzien=None, czesc=None, podstawy=())


def _przyklad(dzialanie: str, z: tuple[str, ...], fakty: tuple[FaktPrzykladu, ...], wynik: str) -> Przyklad:
    krok = KrokRachunku(krok="wynik", dzialanie=dzialanie, z=z, wynik=Decimal(wynik), podstawy=())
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


_STAWKI = (
    _fakt("k_2", "0.12"),
    _fakt("k_3", "0.17"),
    _fakt("k_4", "0.19"),
    _fakt("k_inne", "0.15"),
    _fakt("k_5", "0.08"),
)
_Z_STAWKAMI = ("fakt.k_2", "fakt.k_3", "fakt.k_4", "fakt.k_inne", "fakt.k_5")


def test_mniejsza_z_dwoch_zrodel_bierze_mniejsze() -> None:
    p = _przyklad("mniejsza", ("fakt.k_2", "fakt.k_inne"), _STAWKI, "0.12")
    assert sprawdz_rachunek(p) == ()


def test_wieksza_z_dwoch_zrodel_bierze_wieksze() -> None:
    p = _przyklad("wieksza", ("fakt.k_2", "fakt.k_inne"), _STAWKI, "0.15")
    assert sprawdz_rachunek(p) == ()


def test_mniejsza_z_pieciu_zrodel_bierze_najmniejsze() -> None:
    assert sprawdz_rachunek(_przyklad("mniejsza", _Z_STAWKAMI, _STAWKI, "0.08")) == ()


def test_wieksza_z_pieciu_zrodel_bierze_najwieksze() -> None:
    # Tak liczy `ryczalt/stawka_zastepcza/017`, gdzie `wieksza` ma pięć źródeł.
    assert sprawdz_rachunek(_przyklad("wieksza", _Z_STAWKAMI, _STAWKI, "0.19")) == ()


def test_mniejsza_z_pieciu_zrodel_z_blednym_wynikiem_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_przyklad("mniejsza", _Z_STAWKAMI, _STAWKI, "0.13"))
    assert bledy and "wyliczono 0.08, zapisano 0.13" in bledy[0]


def test_wieksza_z_dwoch_zrodel_z_blednym_wynikiem_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_przyklad("wieksza", ("fakt.k_2", "fakt.k_inne"), _STAWKI, "0.12"))
    assert bledy and "wyliczono 0.15, zapisano 0.12" in bledy[0]


def test_mniejsza_przy_rownych_zrodlach_daje_te_sama_wartosc() -> None:
    fakty = (_fakt("a", "0.10"), _fakt("b", "0.10"))
    assert sprawdz_rachunek(_przyklad("mniejsza", ("fakt.a", "fakt.b"), fakty, "0.10")) == ()


def test_mniejsza_z_jednym_zrodlem_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_przyklad("mniejsza", ("fakt.k_2",), _STAWKI, "0.12"))
    assert bledy and "mniejsza: oczekiwano co najmniej 2 źródeł, jest 1" in bledy[0]


def test_wieksza_bez_zrodel_jest_bledem() -> None:
    bledy = sprawdz_rachunek(_przyklad("wieksza", (), (), "0"))
    assert bledy and "wieksza: oczekiwano co najmniej 2 źródeł, jest 0" in bledy[0]
