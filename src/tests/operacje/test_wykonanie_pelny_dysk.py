"""Pełny dysk w wykonawcy: prawdziwy SQLITE_FULL z SQLite daje odmowę albo oddanie wyniku, a nie błąd programu.

Testy idą przez prawdziwą bazę w katalogu tymczasowym. Firmę i spis źródeł podstawiam, bo ich moduły powstają
w innych krokach. Sesja, blokada i transakcja są prawdziwe.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.baza import wykonanie as tabela
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
ID = "b" * 32
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
# Większe od domyślnego wolnego miejsca w bazie: zapis wymusza wzrost pliku, a limit stron go blokuje
DUZY_TEKST = "x" * (1 << 21)
FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Dane:
    zdarzenie: str


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


def _wykonaj(k: Kontekst, dane: Dane) -> Wynik:
    return Wynik(tekst="ok")


def _operacja() -> Operacja[Dane, Wynik, object, object]:
    return Operacja(
        klucz="test.zapis",
        nazwa="Operacja testowa",
        opis="Zapisuje wiersz wykonania i oddaje wynik.",
        skutek=Skutek.ZAPIS,
        polecenie=Dane,
        wykonaj=_wykonaj,
        pola=(PoleWejscia("zdarzenie", "Zdarzenie"),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
    )


def _zlecenie(op: Operacja[Dane, Wynik, object, object], config: Path) -> Zlecenie[Dane, Wynik, object, object]:
    return Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Dane(zdarzenie="wynik"), id_polecenia=ID)


def _zapytaj(config: Path, zapytanie: str) -> list[tuple[object, ...]]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def _liczba_wierszy(config: Path) -> int:
    (liczba,) = _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji")[0]
    assert isinstance(liczba, int)
    return liczba


def _wpisy(config: Path) -> tuple[object, ...]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return wpisy_polecenia(conn, ID)
    finally:
        conn.close()


def _limit_stron(conn: sqlite3.Connection) -> None:
    # Limit równy bieżącemu rozmiarowi: kolejny zapis, który musi urosnąć, dostaje prawdziwy SQLITE_FULL
    strony = conn.execute("PRAGMA page_count").fetchone()[0]
    conn.execute(f"PRAGMA max_page_count = {strony}")


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)
    conn = otworz(baza_firmy(plik))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return plik


@pytest.fixture
def sr(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def test_pelny_dysk_przy_zapisie_wiersza_daje_odmowe_bez_zapisu(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    op = _operacja()
    prawdziwy: Callable[..., None] = tabela.wstaw

    def wstaw(conn: sqlite3.Connection, **kwargs: Any) -> None:
        _limit_stron(conn)
        prawdziwy(conn, **{**kwargs, "dane_json": DUZY_TEKST})

    monkeypatch.setattr(tabela, "wstaw", wstaw)
    wynik = wykonaj(sr, _zlecenie(op, config))
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.pelny_dysk"
    assert _liczba_wierszy(config) == 0
    assert _wpisy(config) == ()


def test_pelny_dysk_przy_zapisie_wyniku_zostawia_polecenie_w_toku(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Skutek jest już zapisany, więc pełny dysk przy zapisie wyniku nie może dać odmowy ani błędu programu
    op = _operacja()
    prawdziwy: Callable[..., None] = tabela.zapisz_koniec

    def zapisz_koniec(
        conn: sqlite3.Connection,
        id_polecenia: str,
        stan: str,
        wynik_json: str | None,
        odmowa_json: str | None,
        teraz: datetime,
    ) -> None:
        _limit_stron(conn)
        prawdziwy(conn, id_polecenia, stan, DUZY_TEKST, odmowa_json, teraz)

    monkeypatch.setattr(tabela, "zapisz_koniec", zapisz_koniec)
    wynik = wykonaj(sr, _zlecenie(op, config))
    assert wynik.stan is StanWykonania.W_TOKU
    assert wynik.odmowa is None
    assert wynik.uwagi
    assert _liczba_wierszy(config) == 1
