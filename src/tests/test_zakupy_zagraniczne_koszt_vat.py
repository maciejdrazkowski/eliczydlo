"""Nieodliczony VAT importu usług wchodzi do kosztu KPiR albo wartości początkowej środka (C080#1, C215#1).

Oczekiwane kwoty liczone ręcznie: import 10 000 zł netto w PLN, VAT 23 % = 2 300 zł.
  - `brak`: nic nie odliczasz, koszt 10 000 + 2 300 = 12 300 zł;
  - `pojazd-50`: połowa VAT odliczona przy proporcji 100 %, koszt 10 000 + 1 150 = 11 150 zł;
  - `pojazd-50` przy proporcji 60 %: odliczasz 2 300 × 0,5 × 0,6 = 690 zł, koszt 10 000 + 1 610 = 11 610 zł;
  - proporcja 60 %: odliczasz 1 380 zł, koszt 10 000 + 920 = 10 920 zł.
Środek trwały 9 000 zł z `brak`: wartość początkowa 9 000 + 2 070 = 11 070 zł, więc koszt
w KPiR zostaje zerem, a koszt idzie odpisami.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.uslugi import korekty_vat
from tests.stare_fikstury import oznacz_profil_vat
from tests.test_zakupy_zagraniczne import (
    _DOSTAWCA_A,
    _IMPORT_10000,
    _dodaj,
    _koszty_kpir,
    cfg,
    conn,
)

_IMPORT_9000_SRODEK = ("2026-09-08", "DA-SRODEK-1", _DOSTAWCA_A, "PLN", "9000.00", None, None, "9000.00", "0")


@pytest.mark.parametrize(
    ("odliczenie", "oczekiwany_koszt"),
    [("brak", "12300.00"), ("pojazd-50", "11150.00")],
)
def test_nieodliczony_vat_importu_wchodzi_do_kosztu_kpir(cfg, conn, monkeypatch, odliczenie, oczekiwany_koszt):
    # Proporcja art. 90 ustawiona na 100 %: pojazd-50 odlicza połowę VAT, a brak nie odlicza nic.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    # pojazd-50 daje podstawę pojazd_86a: bez rodzaju samochodu program odmawia. Ten test bada VAT i koszt, a nie
    # limit samochodu, więc rodzaj `bez_limitu` (zakup, którego limit nie dotyczy).
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie=odliczenie, samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu")
    )

    assert _koszty_kpir(conn, wynik.okres) == Decimal(oczekiwany_koszt)
    assert wynik.koszt_pln == Decimal(oczekiwany_koszt)


def test_nieodliczony_vat_przy_proporcji_art90_wchodzi_do_kosztu(cfg, conn, monkeypatch):
    monkeypatch.setattr(
        korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.60"))
    )
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="proporcja-art90")

    assert _koszty_kpir(conn, wynik.okres) == Decimal("10920.00")
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "1380.00")]


def test_pojazd_50_przy_proporcji_60_proc_odlicza_udzial_razy_proporcja(cfg, conn, monkeypatch):
    # Ręcznie: VAT 2 300 zł, pojazd 50 % i proporcja 60 %: 2 300 × 0,5 × 0,6 = 690 zł odliczone. Koszt 10 000 +
    # (2 300 − 690) = 11 610 zł. Samo 50 % dawałoby 1 150 zł odliczone, czyli koszt 11 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.60")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )

    assert _koszty_kpir(conn, wynik.okres) == Decimal("11610.00")
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "690.00")]


def test_srodek_z_importem_brak_idzie_z_vat_do_wartosci_poczatkowej(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_9000_SRODEK, odliczenie="brak", srodek_trwaly=True)

    # Wartość początkowa 11 070 zł przekracza 10 000 zł: koszt w KPiR zero, odpisami z ewidencji.
    assert wynik.koszt_pln == Decimal("11070.00")
    assert _koszty_kpir(conn, wynik.okres) == Decimal("0")


def test_import_pojazd_50_bez_rodzaju_samochodu_odmawia_bez_wiersza(cfg, conn, monkeypatch):
    # pojazd-50 daje podstawę pojazd_86a: bez rodzaju program nie zna limitu z pkt 46, 46a, 47, więc odmawia przed zapisem
    # faktury. Nie zostaje ani faktura, ani wpis KPiR. Dla kontrastu rodzaj `bez_limitu` przechodzi: koszt 10 000 +
    # połowa VAT 1 150 = 11 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pojazd-50")
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert "bez_limitu" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    # Fixture zapisuje remanent początkowy jako wpis KPiR (zrodlo_typ = 'remanent_poczatkowy'), więc liczy się
    # tylko wpis z tej faktury.
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0

    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )
    assert _koszty_kpir(conn, wynik.okres) == Decimal("11150.00")
