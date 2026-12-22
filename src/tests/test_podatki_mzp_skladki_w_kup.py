"""`podatki mzp-podstawa` przy skali i podatku liniowym wymaga kwoty składek zaliczonych w KUP, także 0.

Art. 18c ust. 4a powiększa roczny dochód o te składki. Program bierze dochód z zamknięcia KPiR, więc sam nie
wie, ile składek zaliczono w KUP. Brak kwoty ma odmawiać, a nie przyjmować 0 zł po cichu.

Ręcznie, dochód 60 000 zł, dni 365:
- bez składek: 60 000 × 30 / 365 = 4 931,506… → 4 931,51 zł (ust. 4); × 0,5 = 2 465,755 → 2 465,76 zł (ust. 3);
- ze składkami 10 000 zł: 70 000 × 30 / 365 = 5 753,424… → 5 753,42 zł; × 0,5 = 2 876,71 zł.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.test_uslugi_podatki_skladka_i_platnosci import _cfg, conn  # noqa: F401 — fikstura `conn`


def _wylicz(cfg, conn, forma: str, **kwargs):
    return uslugi_podatki.wylicz_podstawe_mzp(
        cfg,
        conn,
        rok=2027,
        forma_opodatkowania=forma,
        dochod_roczny=Decimal("60000"),
        przychod_roczny=Decimal("100000"),
        dni=365,
        **kwargs,
    )


@pytest.mark.parametrize("forma", ["skala", "liniowy"])
def test_bez_skladek_w_kup_skala_i_liniowy_odmawia(tmp_path, conn, forma):
    with pytest.raises(PodatkiError) as blad:
        _wylicz(_cfg(tmp_path), conn, forma)

    assert blad.value.kod == "podatki.skladki_w_kup_brak"


def test_skladki_w_kup_podane_jawnie_zero_daje_wynik(tmp_path, conn):
    wynik = _wylicz(_cfg(tmp_path), conn, "skala", skladki_w_kup=Decimal("0"))

    assert wynik.wyliczona == Decimal("2465.76")
    assert wynik.skladki_w_kup == Decimal("0")


def test_skladki_w_kup_dodaja_sie_do_dochodu(tmp_path, conn):
    wynik = _wylicz(_cfg(tmp_path), conn, "skala", skladki_w_kup=Decimal("10000"))

    assert wynik.wyliczona == Decimal("2876.71")
    assert wynik.skladki_w_kup == Decimal("10000")
