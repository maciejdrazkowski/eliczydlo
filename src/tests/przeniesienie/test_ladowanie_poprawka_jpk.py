"""Powód poprawki z kopii zostaje w nowej bazie, a rodzaj JPK idzie z jawnej mapy tabel.

Baza migrowana prawdziwymi migracjami, dane fikcyjne, katalog tymczasowy.
"""

from __future__ import annotations

import sqlite3
import sys
import types
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import ladowanie
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie, ZapisStary, przenies_zapis, zaladuj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

CZAS = datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc)
ZEGAR = Zegar(CZAS)


@pytest.fixture
def nowa(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = otworz(tmp_path / "nowa.sqlite")
    migruj(conn, teraz=CZAS)
    yield conn
    conn.close()


@pytest.fixture
def stara() -> Iterator[Zrodlo]:
    polaczenie = sqlite3.connect(":memory:")
    yield Zrodlo(polaczenie=polaczenie, konfiguracja={})
    polaczenie.close()


def _wplata(nr: str, kwota_gr: int, powod: str | None = None) -> ZapisStary:
    return ZapisStary(
        z=Pochodzenie("wplata_stara", nr),
        kwota_gr=kwota_gr,
        wiersz={"rodzaj": "PIT_ZALICZKA", "data": "2026-03-20", "okres": "2026-03", "uwagi": None},
        powod=powod,
    )


def _modul(monkeypatch: pytest.MonkeyPatch, nazwa: str, funkcja: Callable[[Zrodlo, Cel], None]) -> str:
    # `zaladuj` importuje moduł po nazwie, więc podstawiamy go w `sys.modules`.
    modul = types.ModuleType(f"eliczydlo.przeniesienie.moduly.{nazwa}")
    modul.__dict__["LADOWANIE"] = (Ladowanie(Faza.ZAPISY, funkcja),)
    monkeypatch.setitem(sys.modules, modul.__name__, modul)
    return nazwa


def test_poprawka_zachowuje_powod_z_kopii(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def przenies(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000), _wplata("2", -59999, powod="pomyłka w kwocie wpłaty"))

    modul = _modul(monkeypatch, "poprawka_powod", przenies)

    zaladuj(stara, nowa, (modul,), (), ZEGAR)

    assert nowa.execute("SELECT rodzaj_zapisu, kwota_gr, powod_korekty FROM wplata ORDER BY id").fetchall() == [
        ("pierwotny", 60000, None),
        ("poprawka", -59999, "pomyłka w kwocie wpłaty"),
    ]


def test_poprawka_bez_powodu_dostaje_tekst_o_roznicy(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def przenies(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000), _wplata("2", -59999))

    modul = _modul(monkeypatch, "poprawka_bez_powodu", przenies)

    zaladuj(stara, nowa, (modul,), (), ZEGAR)

    assert nowa.execute("SELECT powod_korekty FROM wplata ORDER BY id").fetchall() == [(None,), ("różnica 1 gr",)]


@pytest.mark.parametrize(
    ("stara_tabela", "rodzaj"),
    [
        ("jpk_v7k_wysylka", "JPK_V7K"),
        ("proba_wysylki_jpk_v7k", "JPK_V7K"),
        ("jpk_v7m_wysylka", "JPK_V7M"),
        ("proba_wysylki_jpk", "JPK_V7M"),
    ],
)
def test_tabela_wysylki_niesie_swoj_rodzaj_jpk(stara_tabela: str, rodzaj: str) -> None:
    assert ladowanie.rodzaj_jpk(stara_tabela) == rodzaj


@pytest.mark.parametrize("stara_tabela", ["proba_wysylki_ksef", "jpk_v7x_wysylka", ""])
def test_nieznana_tabela_wysylki_to_blad(stara_tabela: str) -> None:
    # Brak wpisu w mapie nie może dać domyślnego rodzaju, bo wysyłka trafiłaby do złego złożenia.
    with pytest.raises(ValueError, match="nie ma rodzaju JPK"):
        ladowanie.rodzaj_jpk(stara_tabela)
