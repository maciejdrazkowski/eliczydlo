"""Termin zeznania CIT, zobowiązania i złożenia CIT-8 na małej bazie, z wartościami z opisu kroku N09-1-1b."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
ROK_2025 = Okres(date(2025, 1, 1), date(2025, 12, 31))
ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
# Termin CIT-8 za 2026 wypada 31.03.2027, więc lista pyta o ten miesiąc, a nie o rok 2026.
MARZEC_2027 = Okres(date(2027, 3, 1), date(2027, 3, 31))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "terminy.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, cechy: Cechy) -> Kontekst:
    # Firma od 2020 roku, żeby rok 2025 miał cechy i mógł dostać odmowę z przepisów, a nie z firmy.
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2020, 1, 1), do=None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), firma=firma, przepisy=wczytaj_przepisy())


def _otworz_rok_2026(k: Kontekst) -> None:
    # Zobowiązanie CIT-8 powstaje z zapisanego roku obrotowego, więc rok 2026 musi być otwarty w księgach.
    ksiegi_usluga.otworz_okres(
        k, OtworzOkres("2026", date(2026, 1, 1), date(2026, 12, 31), RodzajOkresu.ZWYKLY, None, None)
    )


def _zloz(k: Kontekst, status: StatusZlozenia, zlozono: datetime, uwagi: str | None = None) -> None:
    rdzen_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj="CIT-8",
            okres="2026",
            zlozono=zlozono,
            status=status,
            zrodlo=ZrodloZlozenia.RECZNIE,
            uwagi=uwagi,
        ),
    )


def test_termin_zeznania_koniec_trzeciego_miesiaca_roku_nastepnego(conn: sqlite3.Connection) -> None:
    termin = cit_usluga.termin_zeznania(_kontekst(conn, SPOLKA_CIT), ROK_2026)
    assert termin.dzien == date(2027, 3, 31)
    assert termin.dzien_ustawowy == date(2027, 3, 31)


def test_termin_zeznania_przed_poczatkiem_przepisow_to_brak_reguly(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        cit_usluga.termin_zeznania(_kontekst(conn, SPOLKA_CIT), ROK_2025)
    assert blad.value.kod == "przepisy.brak_reguly"


@pytest.mark.parametrize(("cechy", "kod"), [(JDG, "cit.nie_podatnik"), (SPOLKA_RYCZALT, "cit.podatnik_na_ryczalcie")])
def test_jdg_i_ryczalt_nie_maja_terminu_ani_zobowiazania(conn: sqlite3.Connection, cechy: Cechy, kod: str) -> None:
    k = _kontekst(conn, cechy)
    with pytest.raises(Odmowa) as blad:
        cit_usluga.termin_zeznania(k, ROK_2026)
    assert blad.value.kod == kod
    assert cit_usluga.zobowiazania(k, MARZEC_2027) == ()
    assert cit_usluga.termin_platnosci(k, PodatekPrzedawnienia.ROCZNY_CIT, ROK_2026) is None


def test_zobowiazanie_zlozenia_cit8_bez_zlozenia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_CIT)
    _otworz_rok_2026(k)
    pozycje = cit_usluga.zobowiazania(k, MARZEC_2027)
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert (pozycja.klucz, pozycja.nazwa, pozycja.kwota) == ("cit.zeznanie", "Złożenie CIT-8", None)
    assert (pozycja.encja, pozycja.encja_id) == ("zeznanie_cit", "2026")
    assert pozycja.termin.dzien == date(2027, 3, 31)
    assert pozycja.zalatwiono is None


def test_termin_platnosci_rocznego_cit_to_dzien_zeznania(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_CIT)
    assert cit_usluga.termin_platnosci(k, PodatekPrzedawnienia.ROCZNY_CIT, ROK_2026) == date(2027, 3, 31)
    assert cit_usluga.termin_platnosci(k, PodatekPrzedawnienia.VAT, ROK_2026) is None


def test_odrzucone_zlozenie_nie_jest_data_zeznania(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_CIT)
    _otworz_rok_2026(k)
    _zloz(k, StatusZlozenia.ODRZUCONE, datetime(2027, 3, 5, 9, 0, tzinfo=WARSZAWA))
    _zloz(k, StatusZlozenia.WYSLANE, datetime(2027, 3, 20, 10, 0, tzinfo=WARSZAWA))
    assert cit_usluga.data_zlozenia_zeznania(k, ROK_2026) == date(2027, 3, 20)
    assert cit_usluga.daty_zeznan(k, ROK_2026) == (date(2027, 3, 20),)
    assert cit_usluga.zobowiazania(k, MARZEC_2027)[0].zalatwiono == date(2027, 3, 20)


def test_cit8_za_2026_jest_na_liscie_terminow_marca_2027(conn: sqlite3.Connection) -> None:
    # Lista pyta o przedział dni terminu. CIT-8 za 2026 ma wpaść w marzec 2027, a nie w rok 2026.
    k = _kontekst(conn, SPOLKA_CIT)
    _otworz_rok_2026(k)
    assert cit_usluga.zobowiazania(k, ROK_2026) == ()
    assert [p.termin.dzien for p in cit_usluga.zobowiazania(k, MARZEC_2027)] == [date(2027, 3, 31)]


def test_przeniesione_zlozenie_i_nowe_dnia_zeznania_sa_porownywalne(conn: sqlite3.Connection) -> None:
    # Przeniesienie zapisuje czas w UTC z `Z`, tak jak nowy zapis. Dzień zeznania bierze się z najstarszego takiego czasu.
    k = _kontekst(conn, SPOLKA_CIT)
    _otworz_rok_2026(k)
    k.conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, utworzono) "
        "VALUES ('urzad', 'CIT-8', '2026', 'UPO-7', '2027-03-20T08:00:00.000Z', 'przyjete', 'program', "
        "'2027-03-20T08:00:00.000Z')"
    )
    k.conn.commit()
    _zloz(k, StatusZlozenia.PRZYJETE, datetime(2027, 3, 25, 10, 0, tzinfo=WARSZAWA))
    assert cit_usluga.data_zlozenia_zeznania(k, ROK_2026) == date(2027, 3, 20)
    assert cit_usluga.zobowiazania(k, MARZEC_2027)[0].zalatwiono == date(2027, 3, 20)


def test_korekta_nie_zmienia_daty_pierwotnej(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_CIT)
    _otworz_rok_2026(k)
    _zloz(k, StatusZlozenia.PRZYJETE, datetime(2027, 3, 20, 10, 0, tzinfo=WARSZAWA))
    _zloz(k, StatusZlozenia.WYSLANE, datetime(2027, 3, 28, 10, 0, tzinfo=WARSZAWA), uwagi="Korekta")
    assert cit_usluga.data_zlozenia_zeznania(k, ROK_2026) == date(2027, 3, 20)
    assert cit_usluga.daty_zeznan(k, ROK_2026) == (date(2027, 3, 20), date(2027, 3, 28))


def test_dzien_zlozenia_liczy_sie_w_polsce(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_CIT)
    # Złożenie o 00:30 w Warszawie to 23:30 dnia poprzedniego w UTC, a dzień zeznania jest w Polsce.
    _zloz(k, StatusZlozenia.WYSLANE, datetime(2027, 3, 31, 0, 30, tzinfo=WARSZAWA))
    assert cit_usluga.data_zlozenia_zeznania(k, ROK_2026) == date(2027, 3, 31)


def test_bez_zlozen_brak_daty_zeznania(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, SPOLKA_CIT)
    assert cit_usluga.data_zlozenia_zeznania(k, ROK_2026) is None
    assert cit_usluga.daty_zeznan(k, ROK_2026) == ()


def test_zobowiazania_roku_sprzed_przepisow_sa_puste(conn: sqlite3.Connection) -> None:
    assert cit_usluga.zobowiazania(_kontekst(conn, SPOLKA_CIT), ROK_2025) == ()
