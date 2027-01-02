"""Umorzenia zaległości: usługa, baza i operacje. Oczekiwane wartości z przykładów N11-1-11 (11-01 do 11-08)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_decyzja
from eliczydlo.moduly.ordynacja import usluga_umorzenie as usluga
from eliczydlo.moduly.ordynacja.dane_decyzja import NowaRata, Zobowiazanie67a, ZapiszDecyzje
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.dane_umorzenie import WycofajUmorzenie, ZapiszUmorzenie, ZrodloUmorzenia
from eliczydlo.moduly.ordynacja.operacje import OPERACJE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

JAN_2026 = Okres.miesiac(2026, 1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "umorzenie.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def osoby(monkeypatch: pytest.MonkeyPatch) -> None:
    # Wspólnicy leżą w tabelach rdzenia, których ten test nie zakłada. Numer wspólnika + 10 to numer osoby.
    def wspolnik(k: Kontekst, wspolnik_id: str | None) -> int | None:
        return None if wspolnik_id is None else 10 + int(wspolnik_id)

    monkeypatch.setattr(usluga, "osoba_wspolnika", wspolnik)
    monkeypatch.setattr(usluga_decyzja, "osoba_wspolnika", wspolnik)


def _firma(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Firma:
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.ZWOLNIONY)
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


ZOO = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
CYWILNA = _firma(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW)


def _kontekst(conn: sqlite3.Connection, dzien: date = date(2027, 3, 6), firma: Firma = ZOO) -> Kontekst:
    zegar = Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, 0, tzinfo=UTC))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=zegar, firma=firma)


def _umorzenie(
    *,
    naleznosc: str = "1000",
    odsetki: str = "0",
    skutek: date = date(2026, 1, 20),
    zobowiazanie: Zobowiazanie67a = Zobowiazanie67a.VAT,
    okres: str = "2026-01",
    zrodlo: ZrodloUmorzenia = ZrodloUmorzenia.DECYZJA,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> ZapiszUmorzenie:
    return ZapiszUmorzenie(
        zobowiazanie=zobowiazanie,
        okres=okres,
        wspolnik_id=wspolnik_id,
        zrodlo=zrodlo,
        skutek=skutek,
        naleznosc=Decimal(naleznosc),
        odsetki=Decimal(odsetki),
        uwagi=None,
        osoba_id=osoba_id,
    )


def _objete(k: Kontekst, zobowiazanie: Zobowiazanie67a = Zobowiazanie67a.VAT) -> Decimal:
    return usluga_decyzja.objete_decyzja(k, zobowiazanie, JAN_2026)


# 11-01: umorzono całą należność i 40 odsetek, więc z zaległości 1 000 zostaje 0, a odsetki nie wchodzą do objętej kwoty.
def test_11_01_umorzenie_calej_naleznosci_zdejmuje_kwote(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="1000", odsetki="40"))
    assert _objete(k) == Decimal("1000")
    assert usluga_decyzja.zaplacono_ratami(k, Zobowiazanie67a.VAT, JAN_2026) == Decimal("0")


# 11-02: umorzono 400 z 1 000, więc pozycja podatku zostaje 600.
def test_11_02_umorzenie_czesci_zostawia_reszte(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="400", odsetki="0"))
    assert _objete(k) == Decimal("400")
    assert Decimal("1000") - _objete(k) == Decimal("600")


# 11-03: umorzono same odsetki 40, więc należność 1 000 zostaje w całości.
def test_11_03_umorzenie_samych_odsetek_nie_zdejmuje_naleznosci(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="0", odsetki="40"))
    assert _objete(k) == Decimal("0")
    assert Decimal("1000") - _objete(k) == Decimal("1000")


# 11-04: po wycofaniu umorzenia 11-01 pozycja podatku wraca do 1 000.
def test_11_04_wycofanie_przywraca_naleznosc(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    umorzenie_id = usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="1000", odsetki="40"))
    usluga.wycofaj_umorzenie(k, WycofajUmorzenie(umorzenie_id=umorzenie_id, powod="Pomyłka we wniosku"))
    assert _objete(k) == Decimal("0")
    assert usluga.umorzenia(k, Zobowiazanie67a.VAT, JAN_2026) == ()
    assert Decimal("1000") - _objete(k) == Decimal("1000")


# 11-05: milczące umorzenie z 2-30 ma dzień skutku 6.03.2027. W dniu 5.03 zapis jest odmową, a w dniu 6.03 przechodzi.
def test_11_05_skutek_z_przyszlosci_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, dzien=date(2027, 3, 5))
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_umorzenie(
            k,
            _umorzenie(skutek=date(2027, 3, 6), okres="2026-12", zrodlo=ZrodloUmorzenia.MILCZACO),
        )
    assert blad.value.kod == "ordynacja.umorzenie_przyszle"
    assert blad.value.pole == "skutek"


def test_11_05_zapis_w_dniu_skutku_przechodzi(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, dzien=date(2027, 3, 6))
    umorzenie_id = usluga.zapisz_umorzenie(
        k,
        _umorzenie(skutek=date(2027, 3, 6), okres="2026-12", zrodlo=ZrodloUmorzenia.MILCZACO),
    )
    assert umorzenie_id > 0
    assert usluga.umorzenia(k, Zobowiazanie67a.VAT, Okres.miesiac(2026, 12))[0].skutek == date(2027, 3, 6)


# 11-06: obie kwoty 0 to odmowa.
def test_11_06_obie_kwoty_zero_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="0", odsetki="0"))
    assert blad.value.kod == "ordynacja.umorzenie_kwota"
    assert blad.value.pole == "naleznosc"


# 11-07: milczące umorzenie dla składki odmawia, a także milczące z dniem skutku przed 1.01.2027.
@pytest.mark.parametrize(
    ("zobowiazanie", "skutek"),
    [
        (Zobowiazanie67a.ZUS_DRA, date(2027, 3, 6)),
        (Zobowiazanie67a.SKLADKA_ZDROWOTNA, date(2027, 3, 6)),
        (Zobowiazanie67a.VAT, date(2026, 12, 31)),
    ],
)
def test_11_07_milczace_odmowa(conn: sqlite3.Connection, zobowiazanie: Zobowiazanie67a, skutek: date) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_umorzenie(
            k,
            _umorzenie(zobowiazanie=zobowiazanie, okres="2026-12", skutek=skutek, zrodlo=ZrodloUmorzenia.MILCZACO),
        )
    assert blad.value.kod == "ordynacja.umorzenie_milczace"
    assert blad.value.pole == "zrodlo"


# 11-08: należność 3 000, z czego 1 000 umorzone i 2 000 w dwóch ratach. Objęte jest 3 000, raz każda część.
def test_11_08_umorzenie_i_raty_sumuja_sie_raz(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    usluga_decyzja.zapisz_decyzje(
        k,
        ZapiszDecyzje(
            zobowiazanie=Zobowiazanie67a.VAT,
            okres="2026-01",
            wspolnik_id=None,
            rodzaj=RodzajUlgi.PODATEK,
            wniosek=None,
            data_decyzji=date(2026, 2, 20),
            doreczono=None,
            kwota=Decimal("2000"),
            oplata_prolongacyjna=None,
            termin_pierwotny=date(2026, 2, 20),
            raty=(
                NowaRata(nr=1, termin_podany=date(2026, 3, 20), kwota=Decimal("1000")),
                NowaRata(nr=2, termin_podany=date(2026, 4, 20), kwota=Decimal("1000")),
            ),
            uwagi=None,
        ),
    )
    usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="1000", odsetki="0"))
    assert _objete(k) == Decimal("3000")


def test_wycofanie_nieznanego_umorzenia_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_umorzenie(k, WycofajUmorzenie(umorzenie_id=999, powod="Pomyłka"))
    assert blad.value.kod == "ordynacja.umorzenie_nieznane"


@pytest.mark.parametrize(
    ("zobowiazanie", "okres"),
    [(Zobowiazanie67a.DOPLATA_ZEZNANIA, "2026-03"), (Zobowiazanie67a.VAT, "2026-13")],
)
def test_okres_w_zlym_formacie_odmowa(conn: sqlite3.Connection, zobowiazanie: Zobowiazanie67a, okres: str) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_umorzenie(k, _umorzenie(zobowiazanie=zobowiazanie, okres=okres))
    assert blad.value.kod == "ordynacja.umorzenie_okres"
    assert blad.value.pole == "okres"


def test_zalicz_pit_w_spolce_cywilnej_bez_wspolnika_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, firma=CYWILNA)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_umorzenie(k, _umorzenie(zobowiazanie=Zobowiazanie67a.ZALICZKA_PIT))
    assert blad.value.kod == "ordynacja.decyzja_bez_wspolnika"


def test_lista_pomija_wycofane_i_podaje_kwoty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="400", odsetki="12.50"))
    wycofane = usluga.zapisz_umorzenie(k, _umorzenie(naleznosc="100", odsetki="0"))
    usluga.wycofaj_umorzenie(k, WycofajUmorzenie(umorzenie_id=wycofane, powod="Pomyłka"))
    wiersze = usluga.umorzenia(k, Zobowiazanie67a.VAT, JAN_2026)
    assert len(wiersze) == 1
    assert wiersze[0].naleznosc == Decimal("400")
    assert wiersze[0].odsetki == Decimal("12.50")


def test_operacje_umorzen_sa_zarejestrowane() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE}
    assert {"ordynacja.umorzenia", "ordynacja.umorzenie_dodaj", "ordynacja.umorzenie_wycofaj"} <= klucze
