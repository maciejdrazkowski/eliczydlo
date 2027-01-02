"""Usługa informacji o cenach transferowych: zobowiązanie w terminie, złożenie, cofnięcie i wielkość firmy.

Wartości oczekiwane są wpisane z opisu kroku i z ustawy. Scenariusze U1 do U3 idą przez JDG z transakcją ponad próg.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.cit import usluga_dokumentacja_tp, usluga_tpr
from eliczydlo.moduly.cit.dane_dokumentacja_tp import (
    DodajTransakcjeTp,
    RodzajTransakcji,
    StronaTransakcji,
    ZapiszDaneDokumentacjiTp,
)
from eliczydlo.moduly.cit.dane_tpr import CofnijZlozenieTpr, OdnotujTpr, PokazTpr, ZapiszWielkoscTpr
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj_przepisy()
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "tpr.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, cechy: Cechy, teraz: datetime) -> Kontekst:
    firma = Firma(
        id="firma-tpr",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), firma=firma, przepisy=PRZEPISY, zegar=Zegar(teraz))


def _jdg_z_transakcja_ponad_prog(k: Kontekst) -> None:
    # 10 000 001 zł towarów z podmiotem powiązanym przekracza próg 10 000 000 zł, więc obowiązek jest.
    usluga_dokumentacja_tp.dodaj_transakcje_tp(
        k,
        DodajTransakcjeTp(
            od=date(2026, 1, 1),
            do=date(2026, 12, 31),
            nazwa="Sprzedaż towarów",
            rodzaj=RodzajTransakcji.TOWAROWA,
            strona=StronaTransakcji.PRZYCHODOWA,
            kwota=Decimal("10000001.00"),
            waluta="PLN",
            dzien_operacji=date(2026, 6, 15),
            powiazany=True,
            raj=False,
            zwolnienie=False,
            podstawa_zwolnienia=None,
        ),
    )
    usluga_dokumentacja_tp.zapisz_dane_dokumentacji(
        k,
        ZapiszDaneDokumentacjiTp(
            od=date(2026, 1, 1),
            do=date(2026, 12, 31),
            mikro_lub_maly=False,
            konsolidacja=False,
            skonsolidowane_sprawozdanie=False,
            przychody_grupy=None,
            dzien_ostatniej_analizy=None,
        ),
    )


def test_u1_zobowiazanie_za_listopad_2027_bez_kwoty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 10, 12, 0, tzinfo=WARSZAWA))
    _jdg_z_transakcja_ponad_prog(k)
    pozycje = usluga_tpr.zobowiazania_tpr(k, Okres.miesiac(2027, 11))
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.klucz == "cit.informacja_tpr"
    assert pozycja.kwota is None
    assert pozycja.termin.dzien == date(2027, 11, 30)
    assert (pozycja.encja, pozycja.encja_id) == ("TPR", "2026")
    assert pozycja.zalatwiono is None


def test_u1_informacja_bez_wielkosci_firmy_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 10, 12, 0, tzinfo=WARSZAWA))
    _jdg_z_transakcja_ponad_prog(k)
    with pytest.raises(Odmowa) as blad:
        usluga_tpr.informacja_tpr(k, Okres.rok(2026))
    assert blad.value.kod == "cit.tpr_brak_wielkosci"


def test_u2_i_u3_zlozenie_ustawia_zalatwiono_a_cofniecie_zdejmuje(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 20, 12, 0, tzinfo=WARSZAWA))
    _jdg_z_transakcja_ponad_prog(k)
    zlozenie_id = usluga_tpr.odnotuj_tpr(
        k,
        OdnotujTpr(rok_koniec=date(2026, 12, 31), zlozono=date(2027, 11, 15), identyfikator="TPR-FIKCYJNY-1"),
    )
    po_zlozeniu = usluga_tpr.zobowiazania_tpr(k, Okres.miesiac(2027, 11))
    assert po_zlozeniu[0].zalatwiono == date(2027, 11, 15)

    usluga_tpr.cofnij_zlozenie_tpr(k, CofnijZlozenieTpr(zlozenie_id=zlozenie_id, powod="Złożono na zły rok"))
    po_cofnieciu = usluga_tpr.zobowiazania_tpr(k, Okres.miesiac(2027, 11))
    assert po_cofnieciu[0].zalatwiono is None


def test_wielkosc_firmy_zapisana_daje_zakres_i_nie_zostaje_po_odmowie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 10, 12, 0, tzinfo=WARSZAWA))
    _jdg_z_transakcja_ponad_prog(k)
    with pytest.raises(Odmowa) as blad:
        usluga_tpr.zapisz_wielkosc_tpr(k, ZapiszWielkoscTpr(rok_koniec=date(2026, 12, 31), mikro_lub_maly=None))
    assert blad.value.kod == "cit.tpr_brak_wielkosci"

    wynik = usluga_tpr.zapisz_wielkosc_tpr(k, ZapiszWielkoscTpr(rok_koniec=date(2026, 12, 31), mikro_lub_maly=True))
    assert wynik.ustalenie("zakres_pozostalych").wartosc == "bez_informacji_finansowych"


def test_zobowiazanie_poza_terminem_okresu_jest_puste(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 10, 12, 0, tzinfo=WARSZAWA))
    _jdg_z_transakcja_ponad_prog(k)
    assert usluga_tpr.zobowiazania_tpr(k, Okres.miesiac(2027, 5)) == ()


def test_rok_bez_konca_w_dniu_podanym_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 10, 12, 0, tzinfo=WARSZAWA))
    with pytest.raises(Odmowa) as blad:
        usluga_tpr.pokaz_tpr(k, PokazTpr(rok_koniec=date(2026, 12, 30)))
    assert blad.value.kod == "cit.tpr_rok_nie_konczy_sie"


def test_cofnij_cudze_zlozenie_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG, datetime(2027, 11, 20, 12, 0, tzinfo=WARSZAWA))
    cudze_id = usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj="CIT-8",
            okres="2026",
            zlozono=datetime(2027, 3, 20, tzinfo=WARSZAWA),
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
            identyfikator=None,
            uwagi=None,
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_tpr.cofnij_zlozenie_tpr(k, CofnijZlozenieTpr(zlozenie_id=cudze_id, powod="Pomyłka"))
    assert blad.value.kod == "cit.tpr_zlozenie_obce"

