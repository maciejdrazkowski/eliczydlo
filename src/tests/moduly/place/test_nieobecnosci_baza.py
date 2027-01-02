"""Tabela zasiłków i przerw: zapis, odczyt czynnych wierszy i podstawa z poprzedniego zasiłku."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.baza_nieobecnosci import czynne, dodaj, poprzednia_podstawa
from eliczydlo.moduly.place.dane_nieobecnosci import (
    KodNieobecnosci,
    PoprzedniaPodstawa,
    PrzyczynaChoroby,
    RodzajOpieki,
    WariantWniosku,
    WierszNieobecnosci,
)
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.silnik.baza.zapis import cofnij
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa

# Umowa i osoba nie są tu zakładane. Ich tabele i klucze obce mają własne testy.
UMOWA = 7
TERAZ = datetime(2027, 1, 12, 10, 30, tzinfo=UTC)
PRZERWY = (
    KodNieobecnosci.K111,
    KodNieobecnosci.K121,
    KodNieobecnosci.K122,
    KodNieobecnosci.K131,
    KodNieobecnosci.K151,
    KodNieobecnosci.K152,
)
WSZYSTKIE_KODY = tuple(KodNieobecnosci)
PIERWSZE_DZIESIEC_DNI = Okres(date(2027, 1, 1), date(2027, 1, 10))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "nieobecnosci.sqlite")
    polaczenie.execute("PRAGMA foreign_keys = OFF")
    yield polaczenie
    polaczenie.close()


def _wiersz(kod: KodNieobecnosci, okres: Okres = PIERWSZE_DZIESIEC_DNI) -> WierszNieobecnosci:
    """Wiersz nowy: przerwa bez świadczenia, a zasiłek wypłacony przez płatnika z dniami i kwotą."""
    przerwa = kod in PRZERWY
    return WierszNieobecnosci(
        umowa_placowa_id=UMOWA,
        miesiac_naleznosci="2027-01",
        kod=kod,
        okres=okres,
        utworzono=TERAZ,
        wyplaca=None if przerwa else Wyplacajacy.PLATNIK,
        dni=None if przerwa else 10,
        kwota=None if przerwa else Decimal("1000.00"),
    )


def _jeden(conn: sqlite3.Connection, id_: int) -> WierszNieobecnosci:
    (wiersz,) = [w for w in czynne(conn, UMOWA, None, WSZYSTKIE_KODY) if w.id == id_]
    return wiersz


def test_kazdy_kod_zapisany_i_odczytany(conn: sqlite3.Connection) -> None:
    wstawione = {kod: dodaj(conn, _wiersz(kod)) for kod in WSZYSTKIE_KODY}
    odczytane = czynne(conn, UMOWA, None, WSZYSTKIE_KODY)
    assert {w.kod: w.id for w in odczytane} == wstawione
    for w in odczytane:
        assert w == replace(_wiersz(w.kod), id=w.id)


@pytest.mark.parametrize("opieka", list(RodzajOpieki))
def test_kazdy_rodzaj_opieki_zapisany_i_odczytany(conn: sqlite3.Connection, opieka: RodzajOpieki) -> None:
    id_ = dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), rodzaj_opieki=opieka))
    assert _jeden(conn, id_).rodzaj_opieki is opieka


@pytest.mark.parametrize("wariant", list(WariantWniosku))
def test_kazdy_wariant_wniosku_zapisany_i_odczytany(conn: sqlite3.Connection, wariant: WariantWniosku) -> None:
    # Wariant ma tylko wiersz przeniesiony, więc test zapisuje go jako przeniesiony.
    id_ = dodaj(conn, replace(_wiersz(KodNieobecnosci.K311), przeniesione=True, wariant_wniosku=wariant))
    assert _jeden(conn, id_).wariant_wniosku is wariant


@pytest.mark.parametrize("przyczyna", list(PrzyczynaChoroby))
def test_kazda_przyczyna_zapisana_i_odczytana(conn: sqlite3.Connection, przyczyna: PrzyczynaChoroby) -> None:
    id_ = dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), przyczyna=przyczyna))
    assert _jeden(conn, id_).przyczyna is przyczyna


def test_oba_wyplacajace_zapisane_i_odczytane(conn: sqlite3.Connection) -> None:
    # Wypłacający ZUS nie ma dni ani kwoty w wierszu, bo płaci je ZUS poza programem.
    zus = dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), wyplaca=Wyplacajacy.ZUS, dni=None, kwota=None))
    platnik = dodaj(conn, _wiersz(KodNieobecnosci.K313))
    assert _jeden(conn, zus).wyplaca is Wyplacajacy.ZUS
    assert _jeden(conn, platnik).wyplaca is Wyplacajacy.PLATNIK


def test_pelny_wiersz_przeniesiony_wraca_bez_zmian(conn: sqlite3.Connection) -> None:
    wiersz = WierszNieobecnosci(
        umowa_placowa_id=UMOWA,
        miesiac_naleznosci="2027-02",
        kod=KodNieobecnosci.K311,
        okres=Okres(date(2027, 2, 1), date(2027, 3, 31)),
        utworzono=TERAZ,
        wyplaca=Wyplacajacy.ZUS,
        dni=20,
        kwota=Decimal("1234.56"),
        w_tym_podwyzszenie=Decimal("50.00"),
        podstawa_wymiaru=Decimal("4271.355"),
        data_wyplaty=date(2027, 2, 28),
        lista_plac_id=None,
        rodzaj_opieki=RodzajOpieki.CHORE_DZIECKO_DO_14,
        przyczyna=PrzyczynaChoroby.CHOROBA,
        drugi_rodzic=True,
        wniosek_30a_data=date(2027, 1, 20),
        data_porodu=date(2027, 1, 25),
        urodzenie_dziecka=date(2024, 5, 1),
        inni_moga_zapewnic_opieke=False,
        wymiar_pracy=Decimal("0.5"),
        zasilek_bezrobotnej=Decimal("1200.00"),
        rodzicielski_w_pierwszym_roku=True,
        przeniesione=True,
        pobiera_wynagrodzenie=False,
        wariant_wniosku=WariantWniosku.ART_30A,
        dziecko_do_2_lat=True,
        pobiera_zasilek_bezrobotnych=False,
        dni_czesci_drugiego_rodzica=5,
        nie_wykorzystano_rodzicielskiego=False,
        wyrownanie_do_100=True,
        wyrownanie_macierzynskiego=Decimal("321.10"),
        wyrownanie_miesiac_naleznosci="2027-02",
        obliczenie_id=None,
    )
    id_ = dodaj(conn, wiersz)
    assert _jeden(conn, id_) == replace(wiersz, id=id_)


@pytest.mark.parametrize(
    ("kolumna", "wartosc"),
    [
        ("kod", "212"),
        ("rodzaj_opieki", "nieznany"),
        ("przyczyna", "katar"),
        ("wyplaca", "bank"),
        ("drugi_rodzic", 2),
    ],
)
def test_wartosc_spoza_listy_odrzucona(conn: sqlite3.Connection, kolumna: str, wartosc: str | int) -> None:
    wartosci: dict[str, str | int | None] = {
        "umowa_placowa_id": UMOWA,
        "miesiac_naleznosci": "2027-01",
        "kod": "311",
        "od": "2027-01-01",
        "do": "2027-01-10",
        "wyplaca": "platnik",
        "dni": 10,
        "kwota_gr": 100000,
        "utworzono": "2027-01-12T10:30:00.000Z",
    }
    wartosci[kolumna] = wartosc
    kolumny = ", ".join(f'"{nazwa}"' for nazwa in wartosci)
    znaki = ", ".join("?" for _ in wartosci)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute(
            f'INSERT INTO zasilek_nieobecnosc ({kolumny}) VALUES ({znaki})',
            tuple(wartosci.values()),
        )


def test_okres_przez_dwa_miesiace_odrzucony(conn: sqlite3.Connection) -> None:
    wiersz = replace(
        _wiersz(KodNieobecnosci.K311, Okres(date(2027, 5, 20), date(2027, 6, 10))),
        miesiac_naleznosci="2027-05",
    )
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        dodaj(conn, wiersz)


def test_przeniesiony_okres_przez_dwa_miesiace_zapisany(conn: sqlite3.Connection) -> None:
    okres = Okres(date(2027, 5, 20), date(2027, 6, 10))
    wiersz = replace(
        _wiersz(KodNieobecnosci.K311, okres),
        miesiac_naleznosci="2027-05",
        przeniesione=True,
        wyplaca=None,
        dni=None,
        kwota=None,
    )
    id_ = dodaj(conn, wiersz)
    odczytany = _jeden(conn, id_)
    assert odczytany.przeniesione is True
    assert odczytany.okres == okres


def test_zus_z_kwota_odrzucony(conn: sqlite3.Connection) -> None:
    # Wiersz ma dni i kwotę z `_wiersz`, a ZUS wypłaca je poza programem, więc baza odmawia.
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), wyplaca=Wyplacajacy.ZUS))


def test_poprzednia_podstawa_z_zasilku_313(conn: sqlite3.Connection) -> None:
    dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), podstawa_wymiaru=Decimal("4271.355")))
    assert poprzednia_podstawa(conn, UMOWA, date(2027, 2, 28)) == PoprzedniaPodstawa(
        koniec=date(2027, 1, 10), podstawa=Decimal("4271.355")
    )
    # Zasiłek kończy się 10.01, więc nie jest zakończony przed 10.01.
    assert poprzednia_podstawa(conn, UMOWA, date(2027, 1, 10)) is None


def test_poprzednia_podstawa_pomija_przerwe_i_wyrownanie(conn: sqlite3.Connection) -> None:
    dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), podstawa_wymiaru=Decimal("4271.355")))
    dodaj(conn, _wiersz(KodNieobecnosci.K111, Okres(date(2027, 1, 11), date(2027, 1, 20))))
    dodaj(conn, _wiersz(KodNieobecnosci.K315, Okres(date(2027, 1, 21), date(2027, 1, 25))))
    assert poprzednia_podstawa(conn, UMOWA, date(2027, 2, 28)) == PoprzedniaPodstawa(
        koniec=date(2027, 1, 10), podstawa=Decimal("4271.355")
    )


def test_cofniety_wiersz_niewidoczny_w_czynne(conn: sqlite3.Connection) -> None:
    id_ = dodaj(conn, replace(_wiersz(KodNieobecnosci.K313), podstawa_wymiaru=Decimal("4271.355")))
    with transakcja(conn):
        cofnij(conn, "zasilek_nieobecnosc", id_, powod="Błędna podstawa", teraz=TERAZ)
    assert id_ not in [w.id for w in czynne(conn, UMOWA, None, (KodNieobecnosci.K313,))]
    assert poprzednia_podstawa(conn, UMOWA, date(2027, 2, 28)) is None


def test_czynne_filtruje_okres_i_kod(conn: sqlite3.Connection) -> None:
    styczen = dodaj(conn, _wiersz(KodNieobecnosci.K311))
    dodaj(
        conn,
        replace(_wiersz(KodNieobecnosci.K311, Okres(date(2027, 2, 1), date(2027, 2, 10))), miesiac_naleznosci="2027-02"),
    )
    assert [w.id for w in czynne(conn, UMOWA, Okres.miesiac(2027, 1), (KodNieobecnosci.K311,))] == [styczen]
    assert czynne(conn, UMOWA, Okres.miesiac(2027, 1), (KodNieobecnosci.K313,)) == ()
