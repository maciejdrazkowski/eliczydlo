"""Fikcyjne firmy porównania: pokrycie zestawów cech i dane, które muszą się zgadzać z przepisem."""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from pathlib import Path

from eliczydlo.silnik.firma import (
    DOPUSZCZALNE,
    DOPUSZCZALNE_WSPOLNIKA,
    Cechy,
    Forma,
    Ksiega,
    Opodatkowanie,
    StatusVat,
)
from porownanie.firmy import FirmaFikcyjna, wczytaj_wszystkie

KATALOG = Path(__file__).resolve().parents[2] / "porownanie" / "firmy"
FIRMY = wczytaj_wszystkie(KATALOG)
WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def _cechy_wszystkich_okresow() -> list[Cechy]:
    return [okres.cechy for f in FIRMY for okres in f.firma.okresy]


def _nip_ma_poprawna_sume_kontrolna(nip: str) -> bool:
    if len(nip) != 10 or not nip.isdigit():
        return False
    reszta = sum(int(cyfra) * waga for cyfra, waga in zip(nip, WAGI_NIP)) % 11
    return reszta != 10 and reszta == int(nip[9])


def _zmienia_rok_po_przelaczeniu(f: FirmaFikcyjna) -> bool:
    dzien = f.dzien_przelaczenia
    if dzien is None:
        return False
    return any(okres.okno.od.year > dzien.year for okres in f.firma.okresy)


def _zmienia_cechy_przed_przelaczeniem(f: FirmaFikcyjna) -> bool:
    dzien = f.dzien_przelaczenia
    if dzien is None:
        return False
    poczatek = f.firma.okresy[0].okno.od
    return any(poczatek < okres.okno.od <= dzien for okres in f.firma.okresy[1:])


def test_firmy_maja_identyfikatory_od_F01_do_F21():
    assert tuple(f.firma.id for f in FIRMY) == tuple(f"F{numer:02d}" for numer in range(1, 22))


def test_firmy_pokrywaja_20_zestawow_dopuszczalnych():
    assert len(set(DOPUSZCZALNE)) == 20
    assert set(_cechy_wszystkich_okresow()) == set(DOPUSZCZALNE)


def test_kazda_forma_firmy_z_opisu_jest_reprezentowana():
    cechy = _cechy_wszystkich_okresow()
    assert {c.forma for c in cechy} == set(Forma)
    assert {c.ksiega for c in cechy} == set(Ksiega)
    assert {c.opodatkowanie for c in cechy} == set(Opodatkowanie)
    assert {c.vat for c in cechy} == set(StatusVat)


def test_nipy_maja_poprawna_sume_kontrolna_i_sa_rozne():
    nipy = [f.nip for f in FIRMY]
    assert all(_nip_ma_poprawna_sume_kontrolna(nip) for nip in nipy)
    assert len(set(nipy)) == 21


def test_F02_ma_dane_z_opisu():
    f02 = next(f for f in FIRMY if f.firma.id == "F02")
    assert f02.firma.nazwa == "Firma Próbna F02"
    assert f02.nip == "1122003017"
    assert f02.stary_program is True
    assert f02.dzien_przelaczenia == date(2026, 11, 1)
    assert f02.firma.okresy[0].okno.od == date(2026, 1, 1)
    assert f02.firma.okresy[0].cechy == Cechy(
        Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY
    )


def test_firma_ze_starym_programem_ma_przelaczenie_w_srodku_roku():
    for f in FIRMY:
        if f.stary_program:
            assert f.dzien_przelaczenia is not None, f.firma.id
            assert date(2026, 3, 1) <= f.dzien_przelaczenia <= date(2026, 11, 30), f.firma.id


def test_firma_bez_starego_programu_nie_ma_dnia_przelaczenia():
    bez_starego = [f.firma.id for f in FIRMY if not f.stary_program]
    # F06 i F14 mają wspólnika na ryczałcie, którego stary program nie przyjmuje.
    assert bez_starego == ["F06", "F14", "F16", "F17", "F18", "F19", "F20", "F21"]
    assert all(f.dzien_przelaczenia is None for f in FIRMY if not f.stary_program)


def test_co_najmniej_jedna_firma_zmienia_rok_po_przelaczeniu():
    assert [f.firma.id for f in FIRMY if _zmienia_rok_po_przelaczeniu(f)] == ["F09"]


def test_jedna_firma_zmienia_cechy_przed_przelaczeniem():
    assert [f.firma.id for f in FIRMY if _zmienia_cechy_przed_przelaczeniem(f)] == ["F11"]


def test_wspolnicy_maja_cechy_z_dopuszczalnych_wspolnikow():
    for f in FIRMY:
        for wspolnik in f.firma.wspolnicy:
            assert f.firma.cechy_wspolnika(wspolnik.id, wspolnik.okno.od) in DOPUSZCZALNE_WSPOLNIKA


def test_udzialy_wspolnikow_sumuja_sie_do_jednosci():
    for f in FIRMY:
        for poczatek in {w.okno.od for w in f.firma.wspolnicy}:
            aktywni = [w for w in f.firma.wspolnicy if w.okno.zawiera(poczatek)]
            suma = sum((Fraction(w.udzial_licznik, w.udzial_mianownik) for w in aktywni), Fraction(0))
            assert suma == 1, f.firma.id
