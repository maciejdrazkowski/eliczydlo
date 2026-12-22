"""Próg z art. 25 ust. 18 ustawy o CIT: zaliczki, których podatek pomniejszony o
wpłacone zaliczki nie przekracza 1000 zł, nie trzeba wpłacać.

Dowód jest w `Zaliczka.do_zaplaty` (kwota do wpłaty), a nie w istnieniu stałej.
Oczekiwane wartości liczone ręcznie z przepisu: wpłata = podatek narastająco
minus zapłacone; zwolnienie działa tylko, gdy ta różnica jest ≤ 1000 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.podatki import cit
from eliczydlo.podatki.cit import Zaliczka


def _zaliczka(*, podatek: str, zaplacono: str, prog: Decimal | None) -> Zaliczka:
    return Zaliczka(
        miesiac="2026-06",
        dochod=None,  # type: ignore[arg-type]  # do_zaplaty nie czyta dochodu
        stawka=Decimal("0.19"),
        status_podatnika="pozostaly",
        podatek_narastajaco=Decimal(podatek),
        zaplacono=Decimal(zaplacono),
        wersja_regul="test",
        prog_nie_wplacania=prog,
    )


def test_podatek_ponizej_progu_nie_jest_wplacany() -> None:
    # 900 zł ≤ 1000 zł: zaliczka nie idzie do wpłaty.
    assert _zaliczka(podatek="900", zaplacono="0", prog=Decimal("1000")).do_zaplaty == Decimal("0")


def test_podatek_powyzej_progu_wplacany_w_calosci() -> None:
    # 1500 zł > 1000 zł: wpłaca się całą różnicę, nie nadwyżkę ponad próg.
    assert _zaliczka(podatek="1500", zaplacono="0", prog=Decimal("1000")).do_zaplaty == Decimal("1500")


def test_prog_liczy_sie_od_roznicy_narastajaco() -> None:
    # Za czerwiec 900 zł nie wpłacono. Za lipiec podatek narastająco 1950 zł:
    # różnica 1950 zł przekracza próg, więc wpłaca się 1950 zł, a nie 950 zł.
    za_czerwiec = _zaliczka(podatek="900", zaplacono="0", prog=Decimal("1000"))
    za_lipiec = _zaliczka(podatek="1950", zaplacono="0", prog=Decimal("1000"))
    assert za_czerwiec.do_zaplaty == Decimal("0")
    assert za_lipiec.do_zaplaty == Decimal("1950")


def test_wplaty_przed_zaliczka_odejmuja_sie_przed_progiem() -> None:
    # Podatek narastająco 1500 zł, wpłacono 900 zł: różnica 600 zł ≤ 1000 zł, więc zaliczka do wpłaty wynosi zero.
    # Próg działa na różnicy po wpłatach, a nie na samym podatku, który przekracza 1000 zł.
    assert _zaliczka(podatek="1500", zaplacono="900", prog=Decimal("1000")).do_zaplaty == Decimal("0")


def test_roznica_rowna_progowi_nie_jest_wplacana() -> None:
    # Podatek 1500 zł, wpłacono 500 zł: różnica dokładnie 1000 zł. Próg jest włącznie („nie przekracza”), więc zero.
    assert _zaliczka(podatek="1500", zaplacono="500", prog=Decimal("1000")).do_zaplaty == Decimal("0")


def test_roznica_powyzej_progu_o_grosz_wplacana_w_calosci() -> None:
    # Podatek 1500,01 zł, wpłacono 500 zł: różnica 1000,01 zł przekracza próg, więc wpłaca się całą różnicę,
    # a nie nadwyżkę 0,01 zł ponad próg.
    assert _zaliczka(podatek="1500.01", zaplacono="500", prog=Decimal("1000")).do_zaplaty == Decimal("1000.01")


def test_bez_progu_zaliczka_liczy_sie_jak_dotad() -> None:
    # Przed oknem reguły nie ma zwolnienia: 900 zł idzie do wpłaty.
    assert _zaliczka(podatek="900", zaplacono="0", prog=None).do_zaplaty == Decimal("900")


def test_okno_progu_zaczyna_sie_od_wejscia_w_zycie_ustawy_z_2017() -> None:
    # Art. 25 ust. 18 wszedł w życie 1.01.2018 (ustawa z 27.10.2017, Dz.U. 2017 poz. 2175, art. 15),
    # więc przed tą datą progu nie ma.
    assert cit._prog_nie_wplacania(date(2017, 12, 31)) is None
    assert cit._prog_nie_wplacania(date(2018, 1, 1)) == Decimal("1000")
    # Zaliczka za styczeń 2026 r. (liczona na 31.01.2026) ma próg: okno nie zaczyna się od daty tekstu jednolitego.
    assert cit._prog_nie_wplacania(date(2026, 1, 31)) == Decimal("1000")
    assert cit._prog_nie_wplacania(date(2026, 3, 17)) == Decimal("1000")
    assert cit._prog_nie_wplacania(date(2026, 12, 31)) == Decimal("1000")


def test_zaliczka_styczniowa_2026_800_zl_nie_idzie_do_wplaty() -> None:
    # Zaliczka za styczeń 2026 r., podatek narastająco 800 zł, nic nie wpłacono: 800 ≤ 1000 zł, więc 0 zł do wpłaty.
    # Przed poprawką prog dla 20.01.2026 był None i wpłata wynosiła 800 zł.
    assert _zaliczka(
        podatek="800", zaplacono="0", prog=cit._prog_nie_wplacania(date(2026, 1, 20))
    ).do_zaplaty == Decimal("0")
