"""Zapis, storno i poprawka na prawdziwych migracjach 0001 i 0002. Dane są fikcyjne, baza w katalogu tymczasowym."""

from __future__ import annotations

import sqlite3
import sys
import types
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, WyborSprawy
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


def _wplata(nr: str, kwota_gr: int, okres: str = "2026-03", powod: str | None = None) -> ZapisStary:
    return ZapisStary(
        z=Pochodzenie("wplata_stara", nr),
        kwota_gr=kwota_gr,
        wiersz={"rodzaj": "PIT_ZALICZKA", "data": "2026-03-20", "okres": okres, "uwagi": None},
        powod=powod,
    )


def _zaplata(nr: str, kwota_gr: int) -> ZapisStary:
    return ZapisStary(
        z=Pochodzenie("zaplata_stara", nr),
        kwota_gr=kwota_gr,
        wiersz={"data": "2026-03-20", "waluta": "PLN", "kwota_wal": None, "sposob": "wyciag", "podzielona": None},
    )


def _modul(monkeypatch: pytest.MonkeyPatch, nazwa: str, funkcja: Callable[[Zrodlo, Cel], None]) -> str:
    # `zaladuj` importuje moduł po nazwie, więc podstawiamy go w `sys.modules` zamiast pisać prawdziwy moduł.
    modul = types.ModuleType(f"eliczydlo.przeniesienie.moduly.{nazwa}")
    modul.__dict__["LADOWANIE"] = (Ladowanie(Faza.ZAPISY, funkcja),)
    monkeypatch.setitem(sys.modules, modul.__name__, modul)
    return nazwa


def _zamknij_rok(nowa: sqlite3.Connection, ksiega: str) -> None:
    nowa.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        (ksiega, "2026-01-01", "2026-12-31", CZAS.isoformat()),
    )


def test_migracje_0001_i_0002_tworza_tabele_uzywane_w_tych_testach(nowa: sqlite3.Connection) -> None:
    tabele = {wiersz[0] for wiersz in nowa.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    assert {"wplata", "zaplata", "zamkniecie", "przeniesienie_id", "przeniesienie_ksiag"} <= tabele


def test_storno_o_tej_samej_kwocie_zeruje_zapis(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def przenies(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000), _wplata("2", -60000))

    modul = _modul(monkeypatch, "storno_zeruje", przenies)

    zaladuj(stara, nowa, (modul,), (), ZEGAR)

    assert nowa.execute("SELECT rodzaj_zapisu, kwota_gr, koryguje_id FROM wplata ORDER BY id").fetchall() == [
        ("pierwotny", 60000, None),
        ("storno", -60000, 1),
    ]
    assert nowa.execute("SELECT SUM(kwota_gr) FROM wplata").fetchone() == (0,)


def test_storno_o_1_gr_mniej_daje_poprawke_z_roznica_1_gr(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def przenies(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000), _wplata("2", -59999))

    modul = _modul(monkeypatch, "storno_roznica", przenies)

    zaladuj(stara, nowa, (modul,), (), ZEGAR)

    assert nowa.execute(
        "SELECT rodzaj_zapisu, kwota_gr, koryguje_id, powod_korekty FROM wplata ORDER BY id"
    ).fetchall() == [("pierwotny", 60000, None, None), ("poprawka", -59999, 1, "różnica 1 gr")]
    assert nowa.execute("SELECT SUM(kwota_gr) FROM wplata").fetchone() == (1,)


def test_stornowany_bez_storna_w_zamknietym_roku_pyta_i_po_wyborze_przenosi_z_roznica(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch
) -> None:
    _zamknij_rok(nowa, "vat")

    def przenies(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000), stornowany=True)

    modul = _modul(monkeypatch, "storno_brak", przenies)

    bez_wyboru = zaladuj(stara, nowa, (modul,), (), ZEGAR)

    assert [s.kod for s in bez_wyboru.sprawy] == ["storno_brak"]
    assert bez_wyboru.sprawy[0].wybory == ("przenies_jak_jest",)
    assert nowa.execute("SELECT COUNT(*) FROM wplata").fetchone() == (0,)

    wybor = WyborSprawy(
        sprawa=bez_wyboru.sprawy[0].sprawa, wybor="przenies_jak_jest", powod="rok zamknięty w starym programie"
    )
    wynik = zaladuj(stara, nowa, (modul,), (wybor,), ZEGAR)

    assert wynik.sprawy == ()
    assert nowa.execute("SELECT rodzaj_zapisu, kwota_gr FROM wplata").fetchall() == [("pierwotny", 60000)]
    assert [r.kolumna for r in wynik.przyjete] == ["status"]


def test_sprawy_z_wplat_i_zaplat_sa_w_jednym_raporcie(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def wplaty(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000), stornowany=True)

    def zaplaty(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "zaplata", _zaplata("1", 123000), stornowany=True)

    a = _modul(monkeypatch, "sprawy_wplaty", wplaty)
    b = _modul(monkeypatch, "sprawy_zaplaty", zaplaty)

    wynik = zaladuj(stara, nowa, (a, b), (), ZEGAR)

    assert [s.kod for s in wynik.sprawy] == ["storno_brak", "storno_brak"]
    assert len({s.sprawa for s in wynik.sprawy}) == 2


@pytest.mark.parametrize("ksiega", ["kpir", "ryczalt", "vat", "handlowe"])
def test_zapis_w_zamknietym_miesiacu_wchodzi_przy_przeniesieniu(
    nowa: sqlite3.Connection, stara: Zrodlo, monkeypatch: pytest.MonkeyPatch, ksiega: str
) -> None:
    # Nowa baza nie ma wyzwalacza zamkniętego okresu dla `wplata`, więc wpis wchodzi przy każdej księdze.
    _zamknij_rok(nowa, ksiega)

    def przenies(_z: Zrodlo, cel: Cel) -> None:
        przenies_zapis(cel, "wplata", _wplata("1", 60000, okres="2026-03"))

    modul = _modul(monkeypatch, "zamkniety_miesiac", przenies)

    wynik = zaladuj(stara, nowa, (modul,), (), ZEGAR)

    assert wynik.odmowy == ()
    assert nowa.execute("SELECT okres, kwota_gr FROM wplata").fetchall() == [("2026-03", 60000)]
