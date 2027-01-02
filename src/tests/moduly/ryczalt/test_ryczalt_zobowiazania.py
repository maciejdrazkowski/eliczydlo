"""Zobowiązania ryczałtu (N02-1-18): przykłady N1 do N6, N9 i N10 z opisu kroku i ich przyjęcie.

Terminy i daty są przepisane z tabeli przykładów, a nie policzone funkcjami, które testujemy. Dzień programu to
5.01.2028, więc wszystkie zdarzenia z 2027 r. są już w przeszłości. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, zapisz_osobe
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu
from eliczydlo.moduly.ryczalt.dane_terminy import KLUCZ_OSWIADCZENIA, KLUCZ_OSWIADCZENIA_MALZONKOW, KLUCZ_WPISU
from eliczydlo.moduly.ryczalt.dane_ustalenia import RozliczenieNajmu, ZapiszRozliczenieNajmu
from eliczydlo.moduly.ryczalt.usluga import dodaj_przychod
from eliczydlo.moduly.ryczalt.usluga_terminy import zobowiazania
from eliczydlo.moduly.ryczalt.usluga_ustalenia import zapisz_rozliczenie_najmu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
ZEGAR = Zegar(datetime(2028, 1, 5, 10, 0, tzinfo=UTC))
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)
NAJEM = ZrodloPrzychodu.NAJEM_PRYWATNY
DZIALALNOSC = ZrodloPrzychodu.DZIALALNOSC
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "zobowiazania.sqlite")
    yield baza
    baza.close()


def _kontekst(conn: sqlite3.Connection, cechy: Cechy, od: date) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od, None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=ZEGAR)


def _przychod(k: Kontekst, data: date, punkt: Punkt, kwota: str, zrodlo: ZrodloPrzychodu = DZIALALNOSC) -> None:
    dodaj_przychod(
        k,
        DodajPrzychod(
            data_uzyskania=data,
            numer_dowodu=f"FV/{data:%Y%m%d}/{punkt.value}",
            zrodlo=zrodlo,
            bez_kontrahenta=None,
            nr_ksef=None,
            kontrahent_kraj=None,
            kontrahent_numer=None,
            data_otrzymania=None,
            uwagi=None,
            pozycje=(
                PozycjaPrzychodu(
                    punkt=punkt,
                    kwota=Decimal(kwota),
                    vat_nalezny=None,
                    powiazany=False if zrodlo is NAJEM else None,
                ),
            ),
            korekta_zwiekszajaca=False,
        ),
    )


def _zamkniecie(conn: sqlite3.Connection, od: str, do: str, utworzono: str) -> None:
    conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        ("ryczalt", od, do, utworzono),
    )
    conn.commit()


def _klucz(wynik: tuple[Zobowiazanie, ...], klucz: str) -> list[Zobowiazanie]:
    return [z for z in wynik if z.klucz == klucz]


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _udzial(osoba_id: int, licznik: int, mianownik: int) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=licznik, mianownik=mianownik, forma=Opodatkowanie.RYCZALT)


def _odswiez(k: Kontekst) -> Kontekst:
    """Wczytuje wspólników z bazy do firmy, bo spółka czyta ich cechy z firmy, a nie z bazy."""
    wiersze = k.conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik ORDER BY id'
    ).fetchall()
    wspolnicy = tuple(
        Wspolnik(
            id=str(wid),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        )
        for wid, nazwa, licznik, mianownik, forma, od, do in wiersze
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy))


# N1: spółka, dwóch wspólników na ryczałcie, pierwszy przychód 15.01.2027; luty 2027: dwa oświadczenia z terminem 22.02.2027.
def test_n1_spolka_dwa_oswiadczenia_z_terminem_22_02_2027(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_RYCZALT, date(2027, 1, 1))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2027, 1, 1), wspolnicy=(_udzial(anna, 1, 2), _udzial(beata, 1, 2))))
    k = _odswiez(k)
    _przychod(k, date(2027, 1, 15), Punkt.P5, "1000")
    oswiadczenia = _klucz(zobowiazania(k, Okres.miesiac(2027, 2)), KLUCZ_OSWIADCZENIA)
    assert len(oswiadczenia) == 2
    assert {(z.termin.dzien, z.encja_id) for z in oswiadczenia} == {
        (date(2027, 2, 22), f"2027/{anna}"),
        (date(2027, 2, 22), f"2027/{beata}"),
    }


# N1, załatwienie: złożone oświadczenie o ryczałcie (kod `ryczalt` w formie PIT) zamyka tylko pozycję tej osoby.
def test_n1_zalatwiono_tylko_dla_osoby_ze_zlozonym_oswiadczeniem(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_RYCZALT, date(2027, 1, 1))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2027, 1, 1), wspolnicy=(_udzial(anna, 1, 2), _udzial(beata, 1, 2))))
    k = _odswiez(k)
    _przychod(k, date(2027, 1, 15), Punkt.P5, "1000")
    rdzen_zapisy.zapisz_oswiadczenie(k, "pit.forma", "ryczalt", Okres.rok(2027), "2027-02-20", date(2027, 2, 20), anna)
    oswiadczenia = _klucz(zobowiazania(k, Okres.miesiac(2027, 2)), KLUCZ_OSWIADCZENIA)
    zalatwione = {z.encja_id: z.zalatwiono for z in oswiadczenia}
    assert zalatwione == {f"2027/{anna}": date(2027, 2, 20), f"2027/{beata}": None}


# N2: JDG na ryczałcie od 2025 r., pierwszy przychód 2027 r. 15.01; luty 2027: brak oświadczenia, jest termin wpisów 22.02.2027.
def test_n2_jdg_od_2025_bez_oswiadczenia_z_terminem_wpisow(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_RYCZALT, date(2025, 1, 1))
    _przychod(k, date(2027, 1, 15), Punkt.P5, "1000")
    wynik = zobowiazania(k, Okres.miesiac(2027, 2))
    assert _klucz(wynik, KLUCZ_OSWIADCZENIA) == []
    assert [z.termin.dzien for z in _klucz(wynik, KLUCZ_WPISU)] == [date(2027, 2, 22)]


# N3: JDG od 1.12.2027, przychód 1.12; grudzień: oświadczenie 31.12.2027.
def test_n3_pierwszy_przychod_w_grudniu_oswiadczenie_31_12(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_RYCZALT, date(2027, 12, 1))
    _przychod(k, date(2027, 12, 1), Punkt.P5, "1000")
    wynik = zobowiazania(k, Okres.miesiac(2027, 12))
    assert [(z.termin.dzien, z.encja_id) for z in _klucz(wynik, KLUCZ_OSWIADCZENIA)] == [(date(2027, 12, 31), "2027")]
    # Wpis za grudzień wypada dopiero 20.01.2028, więc w grudniu go nie ma.
    assert _klucz(wynik, KLUCZ_WPISU) == []


# N4: JDG na skali z najmem prywatnym: brak terminu wpisów, bo najem nie tworzy ewidencji ryczałtu.
def test_n4_jdg_na_skali_z_najmem_bez_terminu_wpisow(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_SKALA_KPIR, date(2027, 1, 1))
    _przychod(k, date(2027, 1, 15), Punkt.P4, "2000", zrodlo=NAJEM)
    wynik = zobowiazania(k, Okres.miesiac(2027, 2))
    assert _klucz(wynik, KLUCZ_WPISU) == []
    assert _klucz(wynik, KLUCZ_OSWIADCZENIA) == []


# N5: CALOSC_PODATNIK od 2027 r. z datą 28.12.2027, najem 10.12.2027; grudzień: oświadczenie małżonków 31.12.2027,
# załatwione 28.12.2027.
def test_n5_calosc_podatnik_oswiadczenie_malzonkow_31_12_zalatwione_28_12(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_SKALA_KPIR, date(2027, 1, 1))
    zapisz_rozliczenie_najmu(
        k,
        ZapiszRozliczenieNajmu(
            od=date(2027, 1, 1),
            do=None,
            sposob=RozliczenieNajmu.CALOSC_PODATNIK,
            udzial_licznik=None,
            udzial_mianownik=None,
            data_oswiadczenia=date(2027, 12, 28),
        ),
    )
    _przychod(k, date(2027, 12, 10), Punkt.P4, "2000", zrodlo=NAJEM)
    wynik = zobowiazania(k, Okres.miesiac(2027, 12))
    malzonkowie = _klucz(wynik, KLUCZ_OSWIADCZENIA_MALZONKOW)
    assert [(z.termin.dzien, z.zalatwiono) for z in malzonkowie] == [(date(2027, 12, 31), date(2027, 12, 28))]


# N6: ryczałt od 2027 r. bez przychodu: brak oświadczenia; wpisy są za każdy miesiąc z ewidencją, także bez wpisów.
# Wpis za grudzień wypada 20.01.2028, więc w roku 2027 są wpisy za styczeń do listopada.
def test_n6_ryczalt_bez_przychodu_bez_oswiadczenia_z_wpisami_za_miesiace(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_RYCZALT, date(2027, 1, 1))
    wynik = zobowiazania(k, Okres.rok(2027))
    assert _klucz(wynik, KLUCZ_OSWIADCZENIA) == []
    assert len(_klucz(wynik, KLUCZ_WPISU)) == 11


# N9: spółka od 2026 r., zmiana udziału 1.07.2027, przychód 15.07; sierpień 2027: brak oświadczenia, jest termin wpisów
# za lipiec, 20.08.2027. Zmiana udziału nie tworzy drugiego oświadczenia, bo okno osoby ciągnie się dalej.
def test_n9_zmiana_udzialu_nie_tworzy_drugiego_oswiadczenia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_RYCZALT, date(2026, 1, 1))
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 1, 1), wspolnicy=(_udzial(anna, 1, 2), _udzial(beata, 1, 2))))
    k = _odswiez(k)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2027, 7, 1), wspolnicy=(_udzial(anna, 1, 4), _udzial(beata, 3, 4))))
    k = _odswiez(k)
    _przychod(k, date(2027, 7, 15), Punkt.P5, "1000")
    wynik = zobowiazania(k, Okres.miesiac(2027, 8))
    assert _klucz(wynik, KLUCZ_OSWIADCZENIA) == []
    assert [z.termin.dzien for z in _klucz(wynik, KLUCZ_WPISU)] == [date(2027, 8, 20)]


# N10: styczeń 2027 zamknięty 10.02.2027; luty 2027: termin wpisów 22.02.2027 zostaje, załatwione 10.02.2027.
def test_n10_zamkniecie_miesiaca_zalatwia_wpis_a_termin_zostaje(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_RYCZALT, date(2026, 1, 1))
    _zamkniecie(conn, "2027-01-01", "2027-01-31", "2027-02-10T08:00:00.000Z")
    wpisy = _klucz(zobowiazania(k, Okres.miesiac(2027, 2)), KLUCZ_WPISU)
    assert [(z.termin.dzien, z.encja_id, z.zalatwiono) for z in wpisy] == [
        (date(2027, 2, 22), "2027-01", date(2027, 2, 10)),
    ]
