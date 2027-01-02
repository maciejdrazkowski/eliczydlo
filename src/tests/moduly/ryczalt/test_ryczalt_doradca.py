"""Funkcje dla doradcy (N02-1-24): przykłady OD1 do OD8 i LN1 do LN8 z opisu kroku.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Reguły czyta prawdziwy zbiór przepisów.
LN6 i LN7 zależą od ewidencji i kursu, więc te dwa idą przez usługę na bazie testowej.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_kurs import WpiszKurs
from eliczydlo.moduly.rdzen.usluga_kurs import wpisz_kurs
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_doradca import DaneLimitu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.reguly_doradca import LIMIT_NA_NASTEPNY_ROK
from eliczydlo.moduly.ryczalt.usluga import dodaj_przychod, limit_ryczaltu, ryczalt_od_danych
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
OD_2024 = Okno(date(2024, 1, 1), None)

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA_EWIDENCJA = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY
)
SPOLKA_ZOO_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

WSPOLNIK_NA_RYCZALCIE = Wspolnik(
    id="wspolnik-1",
    nazwa="Wspólnik fikcyjny",
    udzial_licznik=1,
    udzial_mianownik=1,
    opodatkowanie=Opodatkowanie.RYCZALT,
    okno=OD_2024,
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _firma(okresy: tuple[OkresCech, ...], wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy, wspolnicy=wspolnicy)


def _kontekst(conn: sqlite3.Connection, firma: Firma) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return _kontekst(conn, _firma((OkresCech(okno=OD_2024, cechy=JDG_RYCZALT),)))


def _stawka_p5(przychod: str) -> DaneStawki:
    return DaneStawki(
        punkt=Punkt.P5,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        przychod=Decimal(przychod),
        wczesniej_punkt4=None,
        powiazany=None,
        limit_malzonkow=False,
    )


def _od(
    k: Kontekst,
    stawka: DaneStawki,
    odliczenia: str,
    *,
    cechy: Cechy = JDG_RYCZALT,
    dzien: date = date(2026, 6, 30),
) -> Obliczenie:
    return ryczalt_od_danych(k, stawka, Decimal(odliczenia), cechy=cechy, dzien=dzien)


# OD1: 10 000 minus 1 234,50 daje 8 765,50 przy podstawie 8 766 i stawce 8,5 %; ryczałt 745.
def test_od1_odliczenie_od_przychodu(k: Kontekst) -> None:
    wynik = _od(k, _stawka_p5("10000"), "1234.50")
    assert wynik.kwota("odliczone").wartosc == Decimal("1234.50")
    assert wynik.kwota("przychod").wartosc - wynik.kwota("odliczone").wartosc == Decimal("8765.50")
    assert wynik.kwota("ryczalt").wartosc == Decimal("745")


# OD2: przy odliczeniu 1 234,51 podstawa to 8 765, a ryczałt nadal 745.
def test_od2_podstawa_zaokraglona_w_dol(k: Kontekst) -> None:
    wynik = _od(k, _stawka_p5("10000"), "1234.51")
    assert wynik.kwota("przychod").wartosc - wynik.kwota("odliczone").wartosc == Decimal("8765.49")
    assert wynik.kwota("ryczalt").wartosc == Decimal("745")


# OD3: przy przychodzie 99 ryczałt wynosi 8, a przy 100 wynosi 9 (zaokrąglenie od 50 groszy).
@pytest.mark.parametrize(("przychod", "ryczalt"), [("99", Decimal("8")), ("100", Decimal("9"))])
def test_od3_zaokraglenie_ryczaltu(k: Kontekst, przychod: str, ryczalt: Decimal) -> None:
    assert _od(k, _stawka_p5(przychod), "0").kwota("ryczalt").wartosc == ryczalt


# OD4: 200 000 z odliczeniem 20 000 rozkłada się po 10 000 na każdą część: 90 000 po 8,5 % i 90 000 po 12,5 %.
def test_od4_dwie_czesci_punktu_4(k: Kontekst) -> None:
    stawka = DaneStawki(
        punkt=Punkt.P4,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        przychod=Decimal("200000"),
        wczesniej_punkt4=Decimal(0),
        powiazany=False,
        limit_malzonkow=False,
    )
    wynik = _od(k, stawka, "20000")
    assert wynik.kwota("odliczone_podstawowe").wartosc == Decimal("10000")
    assert wynik.kwota("odliczone_nadwyzki").wartosc == Decimal("10000")
    assert wynik.kwota("ryczalt").wartosc == Decimal("18900")


# OD5: odliczenie większe od przychodu obniża przychód tylko do zera, a ryczałt wychodzi zero.
@pytest.mark.parametrize(("odliczenia", "odjete"), [("99", "99"), ("100", "100"), ("101", "100")])
def test_od5_odliczenie_ponad_przychod(k: Kontekst, odliczenia: str, odjete: str) -> None:
    wynik = _od(k, _stawka_p5("100"), odliczenia)
    assert wynik.kwota("odliczone").wartosc == Decimal(odjete)
    assert wynik.kwota("ryczalt").wartosc == Decimal("0")


# OD6: ujemne odliczenie to odmowa, która wskazuje pole odliczenia.
def test_od6_odliczenie_ujemne_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _od(k, _stawka_p5("100"), "-1")
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.kwota_ujemna", "odliczenia")


# OD7: cechy z doradcy JDG na ryczałcie liczą jak OD1, a cechy spółki z o.o. dają odmowę spółki.
def test_od7_cechy_jdg_na_ryczalcie_jak_od1(k: Kontekst) -> None:
    assert _od(k, _stawka_p5("10000"), "1234.50").kwota("ryczalt").wartosc == Decimal("745")


def test_od7_cechy_spolki_zoo_odmawiaja(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _od(k, _stawka_p5("10000"), "1234.50", cechy=SPOLKA_ZOO_CIT)
    assert blad.value.kod == "ryczalt.spolka_zoo"


# OD8: przed 1 stycznia 2026 nie ma reguły, a od 1 stycznia 2026 OD1 daje 745.
def test_od8_przed_poczatkiem_reguly_brak_przepisu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _od(k, _stawka_p5("10000"), "1234.50", dzien=date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_od8_od_poczatku_reguly_jak_od1(k: Kontekst) -> None:
    wynik = _od(k, _stawka_p5("10000"), "1234.50", dzien=date(2026, 1, 1))
    assert wynik.kwota("ryczalt").wartosc == Decimal("745")


def _limit(dane: DaneLimitu, dzien: date) -> Obliczenie:
    return policz(LIMIT_NA_NASTEPNY_ROK, dane, cechy=JDG_RYCZALT, na_dzien=dzien, przepisy=PRZEPISY)


# LN1: 7 000 000 przy kursie 4,30 z 1.10.2026, liczone 15.11.2026: limit 8 600 000, zapas 1 600 000, kurs ostateczny.
def test_ln1_limit_zapas_i_kurs_ostateczny() -> None:
    wynik = _limit(
        DaneLimitu(
            przychod=Decimal("7000000"),
            tylko_ewidencja=True,
            kurs=Decimal("4.30"),
            dzien_kursu=date(2026, 10, 1),
        ),
        date(2026, 11, 15),
    )
    assert wynik.kwota("limit").wartosc == Decimal("8600000")
    assert wynik.kwota("zapas").wartosc == Decimal("1600000")
    assert wynik.ustalenie("kurs_ostateczny").wartosc is True


# LN2: granica limitu. Zapas 1 / 0 / −1, a mieści się tak / tak / nie.
@pytest.mark.parametrize(
    ("przychod", "zapas", "miesci_sie"),
    [("8599999", Decimal("1"), True), ("8600000", Decimal("0"), True), ("8600001", Decimal("-1"), False)],
)
def test_ln2_granica_limitu(przychod: str, zapas: Decimal, miesci_sie: bool) -> None:
    wynik = _limit(
        DaneLimitu(
            przychod=Decimal(przychod), tylko_ewidencja=True, kurs=Decimal("4.30"), dzien_kursu=date(2026, 10, 1)
        ),
        date(2026, 11, 15),
    )
    assert wynik.kwota("zapas").wartosc == zapas
    assert wynik.ustalenie("miesci_sie").wartosc is miesci_sie


# LN3: 30.09.2026 bierze kurs z 1.10.2025 i jest wstępny; 1.10.2026 i 2.10.2026 biorą kurs z 1.10.2026 i są ostateczne.
def test_ln3_kurs_wstepny_przed_pierwszym_pazdziernika() -> None:
    wynik = _limit(
        DaneLimitu(
            przychod=Decimal("100"), tylko_ewidencja=True, kurs=Decimal("4.25"), dzien_kursu=date(2025, 10, 1)
        ),
        date(2026, 9, 30),
    )
    assert wynik.kwota("limit").wartosc == Decimal("8500000")
    assert wynik.ustalenie("kurs_ostateczny").wartosc is False


@pytest.mark.parametrize("dzien", [date(2026, 10, 1), date(2026, 10, 2)])
def test_ln3_kurs_ostateczny_od_pierwszego_pazdziernika(dzien: date) -> None:
    wynik = _limit(
        DaneLimitu(
            przychod=Decimal("100"), tylko_ewidencja=True, kurs=Decimal("4.30"), dzien_kursu=date(2026, 10, 1)
        ),
        dzien,
    )
    assert wynik.kwota("limit").wartosc == Decimal("8600000")
    assert wynik.ustalenie("kurs_ostateczny").wartosc is True


# LN4: kurs z 2.10.2026 przy liczeniu 15.11.2026 to kurs z innego dnia niż przepis.
def test_ln4_kurs_z_innego_dnia_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(
            DaneLimitu(
                przychod=Decimal("100"), tylko_ewidencja=True, kurs=Decimal("4.30"), dzien_kursu=date(2026, 10, 2)
            ),
            date(2026, 11, 15),
        )
    assert blad.value.kod == "ryczalt.kurs_z_innego_dnia"


# LN5: pusty kurs albo pusty dzień kursu to brak kursu, a odmowa wskazuje pole kursu.
@pytest.mark.parametrize(
    ("kurs", "dzien_kursu"),
    [(None, date(2026, 10, 1)), (Decimal("4.30"), None)],
)
def test_ln5_brak_kursu(kurs: Decimal | None, dzien_kursu: date | None) -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(
            DaneLimitu(przychod=Decimal("100"), tylko_ewidencja=True, kurs=kurs, dzien_kursu=dzien_kursu),
            date(2026, 11, 15),
        )
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.brak_kursu", "kurs")


# LN8: 31.01.2025 z kursem z 1.10.2024 to kurs wstępny, zapas 8 599 900. Przychód −1 to odmowa.
def test_ln8_najstarszy_okres_kurs_wstepny() -> None:
    wynik = _limit(
        DaneLimitu(przychod=Decimal("100"), tylko_ewidencja=True, kurs=Decimal("4.30"), dzien_kursu=date(2024, 10, 1)),
        date(2025, 1, 31),
    )
    assert wynik.kwota("zapas").wartosc == Decimal("8599900")
    assert wynik.ustalenie("kurs_ostateczny").wartosc is False


def test_ln8_przychod_ujemny_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(
            DaneLimitu(przychod=Decimal("-1"), tylko_ewidencja=True, kurs=Decimal("4.30"), dzien_kursu=date(2024, 10, 1)),
            date(2025, 1, 31),
        )
    assert blad.value.kod == "ryczalt.kwota_ujemna"


def _kurs_pazdziernik_2026(k: Kontekst) -> None:
    wpisz_kurs(
        k,
        WpiszKurs(
            waluta="EUR",
            dzien=date(2026, 10, 1),
            jednostek=1,
            kurs=Decimal("4.30"),
            tabela="fikcyjna-tabela",
            data=date(2026, 10, 1),
        ),
    )


def _dodaj(k: Kontekst, numer: str, data: date, *pozycje: PozycjaPrzychodu) -> None:
    dodaj_przychod(
        k,
        DodajPrzychod(
            data_uzyskania=data,
            numer_dowodu=numer,
            zrodlo=ZrodloPrzychodu.DZIALALNOSC,
            bez_kontrahenta=None,
            nr_ksef=None,
            kontrahent_kraj=None,
            kontrahent_numer=None,
            data_otrzymania=None,
            uwagi=None,
            pozycje=pozycje,
        ),
    )


def _p5(kwota: str) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(punkt=Punkt.P5, kwota=Decimal(kwota), vat_nalezny=None, powiazany=None)


# LN6: przychód całej spółki cywilnej z ewidencją to 5 000 000, kurs jak LN1, zapas 3 600 000.
def test_ln6_spolka_cywilna_liczy_przychod_calej_spolki(conn: sqlite3.Connection) -> None:
    k = _kontekst(
        conn,
        _firma((OkresCech(okno=OD_2024, cechy=SPOLKA_CYWILNA_EWIDENCJA),), (WSPOLNIK_NA_RYCZALCIE,)),
    )
    _kurs_pazdziernik_2026(k)
    _dodaj(k, "FV/1", date(2026, 3, 10), _p5("5000000"))
    wynik = limit_ryczaltu(k, date(2026, 11, 15))
    assert wynik.kwota("zapas").wartosc == Decimal("3600000")


# LN7: KPiR do 30.06.2026 i ewidencja od 1.07: cały rok nie jest w ewidencji, więc tylko_ewidencja to nie.
def test_ln7_czesc_roku_w_innej_ksiedze(conn: sqlite3.Connection) -> None:
    k = _kontekst(
        conn,
        _firma(
            (
                OkresCech(okno=Okno(date(2024, 1, 1), date(2026, 6, 30)), cechy=JDG_SKALA_KPIR),
                OkresCech(okno=Okno(date(2026, 7, 1), None), cechy=JDG_RYCZALT),
            )
        ),
    )
    _kurs_pazdziernik_2026(k)
    _dodaj(k, "FV/1", date(2026, 8, 10), _p5("2000"))
    wynik = limit_ryczaltu(k, date(2026, 11, 15))
    assert wynik.ustalenie("tylko_ewidencja").wartosc is False
