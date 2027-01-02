"""Uzupełnianie darowizn i dane darowizn do załącznika PIT/O na bazie SQLite. Dane są fikcyjne.

Wartości oczekiwane są przepisane z opisu kroku N01-4-17, a nie policzone funkcjami, które testujemy.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit import usluga_odliczenia as usluga
from eliczydlo.moduly.pit.dane_odliczenia import (
    DarowiznaZalacznika,
    PytanieOdliczen,
    RodzajDarowizny,
    UzupelnijDarowizne,
)
from eliczydlo.moduly.pit.operacje_odliczenia import OPERACJE_ODLICZEN
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "darowizny.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection, przepisy: Przepisy) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=przepisy, porty=Porty.zabronione())


def _roczne() -> PytanieOdliczen:
    return PytanieOdliczen(rok=2026, wspolnik_id=None, dochod=Decimal("100000"), opodatkowanie=None)


def _pozytek(k: Kontekst, obdarowany_wylaczony: bool | None = None, w_kosztach: bool | None = None) -> int:
    return usluga.dodaj_darowizne(
        k,
        date(2026, 5, 20),
        RodzajDarowizny.POZYTEK,
        Decimal("500"),
        None,
        "Fundacja Fikcyjna",
        "1234",
        "PL",
        obdarowany_wylaczony,
        w_kosztach,
        None,
    )


def _krew(k: Kontekst, litry: str) -> int:
    return usluga.dodaj_darowizne(
        k,
        date(2026, 5, 20),
        RodzajDarowizny.KREW,
        None,
        Decimal(litry),
        None,
        None,
        None,
        None,
        None,
        None,
    )


def _wstaw_bez_kraju(conn: sqlite3.Connection, obdarowany_wylaczony: int | None = 0) -> int:
    """Wiersz starego przeniesienia: darowizna bez kraju, jakiego nowy program by nie przyjął."""
    kursor = conn.execute(
        "INSERT INTO zeznanie_odliczenie (rok, osoba_id, rodzaj, data, kwota_gr, rodzaj_darowizny, obdarowany, "
        "identyfikator_obdarowanego, kraj, obdarowany_wylaczony, w_kosztach, utworzono) "
        "VALUES (2026, NULL, 'darowizna', '2026-05-20', 50000, 'pozytek', 'Fundacja Fikcyjna', '1234', NULL, ?, 0, "
        "'2026-05-21T08:00:00.000Z')",
        (obdarowany_wylaczony,),
    )
    return int(kursor.lastrowid or 0)


# Uzupełnienie: wpis cofa się i zapisuje od nowa, a odpowiedzi z formularza wchodzą w miejsce brakujących.
def test_uzupelnienie_cofa_wpis_i_dopisuje_odpowiedzi(k: Kontekst) -> None:
    stary = _pozytek(k)
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenia_roku(k, _roczne())
    assert blad.value.kod == "pit.darowizna_brak_odpowiedzi"

    nowy = usluga.uzupelnij_darowizne(
        k, UzupelnijDarowizne(id=stary, obdarowany_wylaczony=False, w_kosztach=False, kraj=None)
    )

    assert nowy != stary
    assert baza.czynny_wpis(k.conn, stary) is None
    (wiersz,) = usluga.lista_odliczen(k, 2026, None).wiersze
    assert wiersz.id == nowy
    assert wiersz.kwota == Decimal("500")
    assert usluga.odliczenia_roku(k, _roczne()).pozostale is not None


# Pole bez odpowiedzi zostaje takie, jakie było we wpisie, bo `None` znaczy brak zmiany.
def test_brak_odpowiedzi_nie_zmienia_wpisu(k: Kontekst) -> None:
    stary = _pozytek(k, obdarowany_wylaczony=True, w_kosztach=False)
    nowy = usluga.uzupelnij_darowizne(k, UzupelnijDarowizne(id=stary, obdarowany_wylaczony=None, w_kosztach=None, kraj=None))
    wpis = baza.czynny_wpis(k.conn, nowy)
    assert wpis is not None
    assert wpis.obdarowany_wylaczony is True
    assert wpis.w_kosztach is False
    assert wpis.kraj == "PL"


# Inny numer albo wpis innego rodzaju nie jest darowizną do uzupełnienia.
def test_nieczynna_albo_inna_pozycja_odmawia(k: Kontekst) -> None:
    ikze = usluga.dodaj_ikze(k, date(2026, 3, 15), Decimal("1000"), None)
    for numer in (999, ikze):
        with pytest.raises(Odmowa) as blad:
            usluga.uzupelnij_darowizne(k, UzupelnijDarowizne(id=numer, obdarowany_wylaczony=True, w_kosztach=None, kraj=None))
        assert blad.value.kod == "pit.darowizna_nie_ma"
        assert blad.value.pole == "id"


# Darowizna bez kraju nie wychodzi z uzupełnienia bez kraju, a podany zły kraj jest odmową.
def test_bez_kraju_odmawia_a_poprawny_kraj_zapisuje(k: Kontekst) -> None:
    numer = _wstaw_bez_kraju(k.conn)
    for kraj in (None, "pl"):
        with pytest.raises(Odmowa) as blad:
            usluga.uzupelnij_darowizne(k, UzupelnijDarowizne(id=numer, obdarowany_wylaczony=None, w_kosztach=None, kraj=kraj))
        assert blad.value.kod == "pit.darowizna_brak_kraju"
        assert blad.value.pole == "kraj"

    nowy = usluga.uzupelnij_darowizne(k, UzupelnijDarowizne(id=numer, obdarowany_wylaczony=None, w_kosztach=None, kraj="DE"))
    wpis = baza.czynny_wpis(k.conn, nowy)
    assert wpis is not None
    assert wpis.kraj == "DE"


# Krew nie ma kraju, więc uzupełnienie jej bez kraju przechodzi.
def test_krew_uzupelnia_sie_bez_kraju(k: Kontekst) -> None:
    krew = _krew(k, "0.45")
    nowy = usluga.uzupelnij_darowizne(k, UzupelnijDarowizne(id=krew, obdarowany_wylaczony=None, w_kosztach=None, kraj=None))
    wpis = baza.czynny_wpis(k.conn, nowy)
    assert wpis is not None
    assert wpis.kraj is None
    assert wpis.litry is not None
    assert Decimal(wpis.litry) == Decimal("0.45")


# Załącznik: kwotę krwi 0,45 l liczy reguła, 130 x 0,45 = 58,50 zł, a kraju krew nie ma.
def test_zalacznik_podaje_kwote_krwi_z_reguly(k: Kontekst) -> None:
    krew = _krew(k, "0.45")
    assert usluga.darowizny_zalacznika(k, 2026, None) == (
        DarowiznaZalacznika(
            id=krew,
            rodzaj=RodzajDarowizny.KREW,
            obdarowany=None,
            identyfikator=None,
            kraj=None,
            kwota=Decimal("58.50"),
        ),
    )


# Załącznik idzie po numerze wpisu, a numer darowizny w regule to pozycja w tej samej kolejności.
def test_zalacznik_idzie_po_numerze_wpisu(k: Kontekst) -> None:
    pierwsza = _pozytek(k, obdarowany_wylaczony=False, w_kosztach=False)
    druga = _krew(k, "0.45")
    zalacznik = usluga.darowizny_zalacznika(k, 2026, None)
    assert [z.id for z in zalacznik] == [pierwsza, druga]
    assert [z.rodzaj for z in zalacznik] == [RodzajDarowizny.POZYTEK, RodzajDarowizny.KREW]
    assert [z.kwota for z in zalacznik] == [Decimal("500"), Decimal("58.50")]
    assert zalacznik[0].kraj == "PL"


# Darowizna bez kraju odmawia w załączniku, a pole wskazuje numer pozycji w załączniku.
def test_zalacznik_bez_kraju_odmawia_z_numerem_pozycji(k: Kontekst) -> None:
    _wstaw_bez_kraju(k.conn)
    with pytest.raises(Odmowa) as blad:
        usluga.darowizny_zalacznika(k, 2026, None)
    assert blad.value.kod == "pit.darowizna_brak_kraju"
    assert blad.value.pole == "darowizny.0.kraj"


# Samo liczenie odliczeń kraju nie wymaga, więc darowizna bez kraju nie blokuje zeznania.
def test_liczenie_odliczen_nie_wymaga_kraju(k: Kontekst) -> None:
    _wstaw_bez_kraju(k.conn)
    assert usluga.odliczenia_roku(k, _roczne()).pozostale is not None


def test_operacja_uzupelnij_jest_zapisem(k: Kontekst) -> None:
    (operacja,) = (op for op in OPERACJE_ODLICZEN if op.klucz == "pit.darowizna_uzupelnij")
    assert operacja.skutek is Skutek.ZAPIS
    assert operacja.polecenie is UzupelnijDarowizne
