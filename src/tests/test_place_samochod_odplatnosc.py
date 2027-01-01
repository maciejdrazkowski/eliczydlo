"""Odpłatność pracownika za prywatny użytek samochodu służbowego (art. 12 ust. 2c ustawy o PIT).

Przychodem pracownika jest różnica między wartością z ust. 2a albo 2b a odpłatnością, nigdy poniżej
zera. Rachunek ręczny, lista za luty 2027, wypłata 10.03.2027, gotówka 9000 zł:
- samochód powyżej 60 kW (400 zł miesięcznie) z odpłatnością 150 zł: przychód natury 400 − 150 = 250 zł;
- samochód do 60 kW (250 zł), 15 dni prywatnego użytku: 250 × 15 / 30 = 125 zł, odpłatność 50 zł: 75 zł;
- odpłatność 400 zł przy samochodzie do 60 kW (250 zł): przychód zero, nie minus 150 zł.

Dane fikcyjne: PESEL z poprawną cyfrą kontrolną, nazwisko wymyślone.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_MEZCZYZNA_1990 = "90010112332"  # 1990-01-01, mężczyzna: pracownik z samochodem służbowym
_START = date(2027, 1, 1)


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def jdg(tmp_path: Path, monkeypatch):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=_START, wartosc=Decimal("0"))
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)
    yield cfg, conn
    conn.close()


def _umowa(cfg, conn) -> int:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("stopa wypadkowa"),
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_MEZCZYZNA_1990,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )


def _pozycja(cfg, conn, umowa: int, **kwargs) -> int:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst="2027-02",
        data_wyplaty_tekst="2027-03-10",
        numer_tekst="2/2027",
    )
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista_id,
        umowa_id=umowa,
        brutto_tekst="9000",
        **kwargs,
    ).id


def _natura(conn, pozycja_id: int) -> Decimal:
    return Decimal(conn.execute("SELECT natura FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0])


def test_odplatnosc_zmniejsza_natura_do_roznicy(jdg):
    """Samochód powyżej 60 kW (400 zł), odpłatność 150 zł: przychód natury 250 zł. Gotówka bez zmian."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn)
    pozycja = _pozycja(
        cfg, conn, umowa, samochod="powyzej_60kw", samochod_odplatnosc_tekst="150"
    )

    assert _natura(conn, pozycja) == Decimal("250")
    # Pozycja trzyma przychód: gotówka 9000 zł plus przychód z natury 250 zł.
    brutto = conn.execute("SELECT brutto FROM pozycja_listy_plac WHERE id = ?", (pozycja,)).fetchone()[0]
    assert Decimal(brutto) == Decimal("9250")


def test_odplatnosc_przy_prywatnym_uzyciu_w_czesci_miesiaca(jdg):
    """Samochód do 60 kW, 15 dni: 250 × 15 / 30 = 125 zł, odpłatność 50 zł, przychód 75 zł."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn)
    pozycja = _pozycja(
        cfg,
        conn,
        umowa,
        samochod="do_60kw",
        samochod_dni_tekst="15",
        samochod_odplatnosc_tekst="50",
    )

    assert _natura(conn, pozycja) == Decimal("75")


def test_odplatnosc_wieksza_niz_wartosc_daje_zero_nie_minus(jdg):
    """Odpłatność 400 zł przy samochodzie do 60 kW (250 zł): przychód zero, nie −150 zł."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn)
    pozycja = _pozycja(cfg, conn, umowa, samochod="do_60kw", samochod_odplatnosc_tekst="400")

    assert _natura(conn, pozycja) == Decimal("0")


def test_odplatnosc_bez_samochodu_to_odmowa(jdg):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="samochodu służbowego"):
        _pozycja(cfg, conn, umowa, samochod_odplatnosc_tekst="150")


def test_odplatnosc_bez_kwoty_w_formacie_to_odmowa(jdg):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn)
    with pytest.raises(NieprawidloweDaneError):
        _pozycja(cfg, conn, umowa, samochod="do_60kw", samochod_odplatnosc_tekst="sto")
