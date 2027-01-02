"""Plan kont na prawdziwej bazie: wzorzec, odmowy, analityka, zmiana i wyzwalacz usuwania.

Przykłady kroku 2 są tu jako testy po treści, z wartościami przepisanymi z opisu kroku.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_konto import (
    DodajKonto,
    RodzajKonta,
    TypSalda,
    WczytajPlanWzorcowy,
    ZmienKonto,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy

SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        firma = Firma(
            id="firma-zoo",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2020, 1, 1), do=None), cechy=SPOLKA_ZOO),),
        )
        yield dataclasses.replace(kontekst_testowy(conn), firma=firma)
    finally:
        conn.close()


@pytest.fixture
def plan(k: Kontekst) -> Kontekst:
    usluga.wczytaj_plan_wzorcowy(k, WczytajPlanWzorcowy())
    return k


def _analityczne(k: Kontekst, syntetyka: str, symbol: str, nazwa: str) -> None:
    with transakcja(k.conn):
        usluga.konto_analityczne_w_transakcji(k, syntetyka, symbol, nazwa)


# Wzorzec ma 54 konta. Wiersz nagłówka CSV nie jest kontem, więc liczy się tylko dane.
def test_wzorzec_daje_54_kont(plan: Kontekst) -> None:
    assert len(usluga.konta(plan)) == 54


def test_wzorzec_860_bilansowe_dwustronne_870_wynikowe_po_stronie_wn(plan: Kontekst) -> None:
    konto_860 = usluga.konto(plan, "860")
    konto_870 = usluga.konto(plan, "870")

    assert konto_860.rodzaj is RodzajKonta.BILANSOWE
    assert konto_860.typ_salda is TypSalda.DWUSTRONNE
    assert konto_870.rodzaj is RodzajKonta.WYNIKOWE
    assert konto_870.typ_salda is TypSalda.WN


def test_w_dniu_ma_tylko_konto_100(plan: Kontekst) -> None:
    assert [w.numer for w in usluga.konta(plan) if w.w_dniu] == ["100"]


def test_konta_rosnaco_po_numerze(plan: Kontekst) -> None:
    numery = [w.numer for w in usluga.konta(plan)]

    assert numery == sorted(numery)


def test_drugie_wczytanie_odmawia_plan_juz_jest(plan: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.wczytaj_plan_wzorcowy(plan, WczytajPlanWzorcowy())

    assert blad.value.kod == "ksiegi.plan_juz_jest"


@pytest.mark.parametrize("numer", ["20", "900", "200."])
def test_zly_numer_konta_odmawia(plan: Kontekst, numer: str) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_konto(plan, DodajKonto(numer, "Nowe", RodzajKonta.BILANSOWE, TypSalda.WN, False))

    assert blad.value.kod == "ksiegi.zly_numer_konta"
    assert blad.value.pole == "numer"


def test_drugie_200_odmawia_konto_juz_jest(plan: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_konto(plan, DodajKonto("200", "Drugie", RodzajKonta.BILANSOWE, TypSalda.DWUSTRONNE, False))

    assert blad.value.kod == "ksiegi.konto_juz_jest"
    assert blad.value.pole == "numer"


def test_analityka_299_x_bez_299_odmawia_brak_konta(plan: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_konto(plan, DodajKonto("299.X", "Analityka", None, None, None))

    assert blad.value.kod == "ksiegi.brak_konta"


def test_analityka_200_abc_z_rodzajem_odmawia_konto_pola(plan: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_konto(plan, DodajKonto("200.ABC", "Klient ABC", RodzajKonta.BILANSOWE, None, None))

    assert blad.value.kod == "ksiegi.konto_pola"
    assert blad.value.pole == "rodzaj"


def test_syntetyka_bez_strony_salda_odmawia_konto_pola(plan: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_konto(plan, DodajKonto("510", "Zakupy", RodzajKonta.WYNIKOWE, None, True))

    assert blad.value.kod == "ksiegi.konto_pola"
    assert blad.value.pole == "typ_salda"


def test_konto_analityczne_oddaje_to_samo_id_przy_powtorce(plan: Kontekst) -> None:
    with transakcja(plan.conn):
        pierwsze = usluga.konto_analityczne_w_transakcji(plan, "200", "ABC", "Klient ABC")
        drugie = usluga.konto_analityczne_w_transakcji(plan, "200", "ABC", "Klient ABC")

    assert pierwsze.id == drugie.id


def test_konto_analityczne_1122003017_ma_nadrzedne_200(plan: Kontekst) -> None:
    _analityczne(plan, "200", "1122003017", "Klient testowy")

    wiersz = plan.conn.execute(
        "SELECT p.numer FROM konto a JOIN konto p ON p.id = a.nadrzedne_id WHERE a.numer = ?",
        ("200.1122003017",),
    ).fetchone()

    assert wiersz == ("200",)


def test_analityka_przejmuje_rodzaj_i_strone_salda_od_syntetyki(plan: Kontekst) -> None:
    _analityczne(plan, "200", "1122003017", "Klient testowy")

    analityka = usluga.konto(plan, "200.1122003017")

    assert analityka.rodzaj is RodzajKonta.BILANSOWE
    assert analityka.typ_salda is TypSalda.DWUSTRONNE


def test_dodanie_konta_zapisuje_wpis_w_dzienniku(plan: Kontekst) -> None:
    usluga.dodaj_konto(plan, DodajKonto("510", "Zakupy", RodzajKonta.WYNIKOWE, TypSalda.WN, True))

    wpisy = dziennik.wpisy_polecenia(plan.conn, ID_POLECENIA_TESTOWY)
    assert "ksiegi.konto_dodaj" in [w.operacja for w in wpisy]


def test_zmiana_nie_zmienia_numeru_ani_rodzaju(plan: Kontekst) -> None:
    przed = usluga.konto(plan, "100")

    po = usluga.zmien_konto(plan, ZmienKonto(przed.id, "Kasa główna", False))

    assert (po.numer, po.rodzaj, po.typ_salda) == (przed.numer, przed.rodzaj, przed.typ_salda)
    assert po.nazwa == "Kasa główna"
    assert po.w_dniu is False


def test_zmiana_w_dniu_syntetyki_przechodzi_na_analityke(plan: Kontekst) -> None:
    _analityczne(plan, "200", "ABC", "Klient ABC")
    syntetyka = usluga.konto(plan, "200")

    usluga.zmien_konto(plan, ZmienKonto(syntetyka.id, syntetyka.nazwa, True))

    assert usluga.konto(plan, "200.ABC").w_dniu is True


def test_analityka_nie_ma_wlasnego_w_dniu_odmawia_konto_pola(plan: Kontekst) -> None:
    _analityczne(plan, "200", "ABC", "Klient ABC")
    analityka = usluga.konto(plan, "200.ABC")

    with pytest.raises(Odmowa) as blad:
        usluga.zmien_konto(plan, ZmienKonto(analityka.id, "Klient ABC", True))

    assert blad.value.kod == "ksiegi.konto_pola"
    assert blad.value.pole == "w_dniu"


def test_konto_nie_usuwa_sie(plan: Kontekst) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        plan.conn.execute("DELETE FROM konto WHERE numer = '100'")

