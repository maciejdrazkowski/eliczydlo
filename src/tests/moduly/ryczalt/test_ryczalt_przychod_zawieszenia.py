"""Przychód z dni zawieszenia ryczałtu (N02-1-28): przykłady ZW1 do ZW5 z opisu kroku.

Wartości oczekiwane są przepisane z tabeli przykładów `N02-ryczalt-ulgi-1z4.przyklady.md`, a nie policzone funkcjami,
które testujemy. Zawieszenie zakłada usługa rdzenia, metodę kasową ustawia usługa PIT, a wpisy idą wprost do tabeli
ewidencji. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_kasowa
from eliczydlo.moduly.pit.dane_kasowa import ZapiszMetodeKasowa
from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.dane_dzialalnosc import Zatrudnienie, Zawies
from eliczydlo.moduly.rdzen.usluga import zawies
from eliczydlo.moduly.ryczalt import usluga_podatnik as usluga
from eliczydlo.moduly.ryczalt import usluga_ustalenia, usluga_zmniejszenia
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_podatnik import PrzychodyPodatnika, PytaniePrzychodu
from eliczydlo.moduly.ryczalt.dane_ustalenia import (
    PotwierdzPunkt4Poza,
    RozliczenieNajmu,
    SposobWplat,
    ZapiszRozliczenieNajmu,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

NIP = "1234567890"
ROK = 2027
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
DZIALALNOSC = ZrodloPrzychodu.DZIALALNOSC
NAJEM = ZrodloPrzychodu.NAJEM_PRYWATNY
PYTANIE_ROKU = PytaniePrzychodu(okres=Okres.rok(ROK), wspolnik_id=None)


@pytest.fixture(autouse=True)
def _sposob_miesieczny(monkeypatch: pytest.MonkeyPatch) -> None:
    # Zmniejszeń w tych przykładach nie ma, więc sposób wpłat nie zmienia wyniku.
    monkeypatch.setattr(usluga_zmniejszenia, "sposob_wplat", lambda k, rok, wspolnik_id: SposobWplat.MIESIECZNE)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zawieszenie_ryczaltu.sqlite")
    yield polaczenie
    polaczenie.close()


def _firma(conn: sqlite3.Connection) -> Kontekst:
    k = kontekst_testowy(conn)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2025, 1, 1), do=None), cechy=JDG_RYCZALT),),
    )
    k = replace(k, przepisy=PRZEPISY, firma=firma)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, date(2025, 1, 1), k.zegar.teraz())
    return k


def _zawieszenie_marzec(k: Kontekst) -> None:
    # Pierwszy dzień po przerwie to 1.04, więc ostatni dzień zawieszenia to 31.03, jak w przykładach.
    zawies(
        k,
        Zawies(
            od=date(ROK, 3, 1),
            zatrudnienie=Zatrudnienie.BRAK,
            dzien_wznowienia=date(ROK, 4, 1),
            dzien_wniosku=None,
            wszyscy_wspolnicy=None,
            opieka=False,
            przychody_kasowo=None,
        ),
    )


def _metoda_nie_stosuje(k: Kontekst) -> None:
    usluga_kasowa.zapisz_metode_kasowa(
        k, ZapiszMetodeKasowa(rok=ROK, stosuje=False, data_pisma=None, przychod_poprzedni=None)
    )


def _metoda_stosuje(k: Kontekst) -> None:
    usluga_kasowa.zapisz_metode_kasowa(
        k,
        ZapiszMetodeKasowa(rok=ROK, stosuje=True, data_pisma=date(ROK, 2, 1), przychod_poprzedni=Decimal("100000")),
    )


def _rozliczenie_najmu_podatnika(k: Kontekst) -> None:
    usluga_ustalenia.zapisz_rozliczenie_najmu(
        k,
        ZapiszRozliczenieNajmu(
            od=date(ROK, 1, 1),
            do=None,
            sposob=RozliczenieNajmu.TYLKO_PODATNIK,
            udzial_licznik=None,
            udzial_mianownik=None,
            data_oswiadczenia=None,
        ),
    )


def _potwierdz_najem_poza_firma(k: Kontekst) -> None:
    usluga_ustalenia.potwierdz_punkt4_poza(
        k,
        PotwierdzPunkt4Poza(
            zrodlo=NAJEM, wspolnik_id=None, rok=ROK, do=date(ROK, 12, 31), ma_przychody=False
        ),
    )


def _wpis(k: Kontekst, data: str, rodzaj: str, punkt: str, kwota: str, *, zrodlo: str = "dzialalnosc") -> int:
    # Wpis idzie wprost do tabeli ewidencji, bo tu sprawdzamy wynik części, a nie zapis usługi.
    numer = k.conn.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0]
    kursor = k.conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, rodzaj_wpisu, zrodlo, punkt, "
        "kwota_gr, podmiot_powiazany, dotyczy_id, punkt_reszty, stawka_przeniesiona, rodzaj_zapisu, koryguje_id, "
        "powod_korekty, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 'pierwotny', NULL, NULL, ?)",
        (data, data, f"DOK/{numer}", rodzaj, zrodlo, punkt, int(Decimal(kwota) * 100), "2027-01-01T00:00:00"),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _wartosci(wynik: PrzychodyPodatnika) -> list[Decimal]:
    # Bez wartości części nie ma w sumie, więc test najpierw sprawdza, że żadnej nie brakuje.
    wartosci = [czesc.w_tym_zawieszenie for czesc in wynik.czesci]
    assert None not in wartosci
    return [wartosc for wartosc in wartosci if wartosc is not None]


# ZW1: bez zawieszenia w okresie pole ma 0, P5 1 000 z 15.03.
def test_zw1_bez_zawieszenia_daje_zero(conn: sqlite3.Connection) -> None:
    k = _firma(conn)
    _wpis(k, "2027-03-15", "przychod", "5", "1000")
    assert _wartosci(usluga.przychody_podatnika(k, PYTANIE_ROKU)) == [Decimal("0")]


# ZW2: zawieszenie 1.03 do 31.03, bez metody kasowej: z 1 000 (15.03) w zawieszeniu 1 000, z 2 000 (10.04) nie.
def test_zw2_wpis_z_dni_zawieszenia_wchodzi_do_sumy(conn: sqlite3.Connection) -> None:
    k = _firma(conn)
    _zawieszenie_marzec(k)
    _metoda_nie_stosuje(k)
    _wpis(k, "2027-03-15", "przychod", "5", "1000")
    _wpis(k, "2027-04-10", "przychod", "5", "2000")
    assert sum(_wartosci(usluga.przychody_podatnika(k, PYTANIE_ROKU)), Decimal(0)) == Decimal("1000")


# ZW3: jak ZW2, ale metoda kasowa stosowana: przychód za dni sprzed zawieszenia nie da się wydzielić, więc None.
def test_zw3_metoda_kasowa_daje_none_we_wszystkich_czesciach(conn: sqlite3.Connection) -> None:
    k = _firma(conn)
    _zawieszenie_marzec(k)
    _metoda_stosuje(k)
    _wpis(k, "2027-03-15", "przychod", "5", "1000")
    _wpis(k, "2027-04-10", "przychod", "5", "2000")
    wynik = usluga.przychody_podatnika(k, PYTANIE_ROKU)
    assert wynik.czesci
    assert all(czesc.w_tym_zawieszenie is None for czesc in wynik.czesci)


# ZW4: zbycie środka trwałego 40 000 z 15.03 nie wchodzi do przychodu z dni zawieszenia, więc 0.
def test_zw4_zbycie_nie_wchodzi_do_dni_zawieszenia(conn: sqlite3.Connection) -> None:
    k = _firma(conn)
    _zawieszenie_marzec(k)
    _metoda_nie_stosuje(k)
    _wpis(k, "2027-03-15", "zbycie", "7", "40000")
    wynik = usluga.przychody_podatnika(k, PYTANIE_ROKU)
    assert [czesc.w_tym_zbycie for czesc in wynik.czesci] == [Decimal("40000")]
    assert _wartosci(wynik) == [Decimal("0")]


# ZW5: najem prywatny 2 000 z 15.03 ma 0 w części najmu. Brak odpowiedzi o metodzie kasowej nie zmienia tego zera.
def test_zw5_najem_prywatny_ma_zero_w_swojej_czesci(conn: sqlite3.Connection) -> None:
    k = _firma(conn)
    _zawieszenie_marzec(k)
    _rozliczenie_najmu_podatnika(k)
    _potwierdz_najem_poza_firma(k)
    _wpis(k, "2027-03-15", "przychod", "4", "2000", zrodlo="najem_prywatny")
    wynik = usluga.przychody_podatnika(k, PYTANIE_ROKU)
    assert [czesc.zrodlo for czesc in wynik.czesci] == [NAJEM]
    assert _wartosci(wynik) == [Decimal("0")]


# Dodatkowo: bez zawieszenia w okresie metoda kasowa nie zmienia pola, bo wtedy nie ma czego wydzielać.
def test_bez_zawieszenia_metoda_kasowa_nie_daje_none(conn: sqlite3.Connection) -> None:
    k = _firma(conn)
    _metoda_stosuje(k)
    _wpis(k, "2027-03-15", "przychod", "5", "1000")
    assert _wartosci(usluga.przychody_podatnika(k, PYTANIE_ROKU)) == [Decimal("0")]
