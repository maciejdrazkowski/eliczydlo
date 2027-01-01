"""Nowa wersja programu: numer wydania, porównanie, odmowy i co dalej dla przykładów V1-V8.

Sieć nie jest używana. Port dostaje atrapę albo transport `httpx.MockTransport`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from eliczydlo.moduly.rdzen import usluga_wersja
from eliczydlo.moduly.rdzen.dane_wersja import SprawdzWersje
from eliczydlo.moduly.rdzen.port_wydan import PortWydanGitHub
from eliczydlo.moduly.rdzen.usluga_wersja import porownaj_wersje, sprawdz_wersje
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import PortWydan, Wydanie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import AtrapaWydan, atrapy_portow

ADRES = "https://github.com/maciejdrazkowski/eliczydlo/releases/tag/v0.10.0"
CO_DALEJ_LOKALNIE = "Zamknij program i uruchom nowy instalator. Kopia ksiąg powstanie przed ich aktualizacją."
CO_DALEJ_SERWER = "Nową wersję instaluje administrator serwera."


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "wersja.sqlite")
    yield polaczenie
    polaczenie.close()


def _config(katalog: Path, zrodlo: str | None = None) -> Path:
    tresc = '[firma]\nnazwa = "Firma testowa"\n'
    if zrodlo is not None:
        tresc += f'\n[sekrety]\nzrodlo = "{zrodlo}"\n'
    plik = katalog / "config.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


def _k(conn: sqlite3.Connection, config: Path, wydania: PortWydan) -> Kontekst:
    return replace(kontekst_testowy(conn), config=config, porty=atrapy_portow(wydania=wydania))


def _wersja_programu(monkeypatch: pytest.MonkeyPatch, wersja: str) -> None:
    monkeypatch.setattr(usluga_wersja, "wersja_programu", lambda: wersja)


def _wydanie(numer: str, adres: str = ADRES) -> AtrapaWydan:
    return AtrapaWydan(wydanie=Wydanie(numer=numer, adres=adres))


def _brak_sieci(zadanie: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("brak połączenia", request=zadanie)


def test_v1_wersja_0_10_0_jest_nowa_przy_0_9_0(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.9.0")
    wynik = sprawdz_wersje(_k(conn, _config(tmp_path), _wydanie("v0.10.0")), SprawdzWersje())
    assert wynik.jest_nowa is True
    assert wynik.najnowsza == "v0.10.0"


def test_v2_0_2_i_v0_2_0_to_ta_sama_wersja_bez_nowej(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.2")
    wynik = sprawdz_wersje(_k(conn, _config(tmp_path), _wydanie("v0.2.0")), SprawdzWersje())
    assert wynik.jest_nowa is False


def test_v3_0_3_0_nie_jest_starsza_od_v0_2_9(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.3.0")
    wynik = sprawdz_wersje(_k(conn, _config(tmp_path), _wydanie("v0.2.9")), SprawdzWersje())
    assert wynik.jest_nowa is False


@pytest.mark.parametrize(
    ("a", "b", "znak"),
    [("v0.10.0", "0.9.0", 1), ("0.2", "v0.2.0", 0), ("v0.2.9", "0.3.0", -1)],
)
def test_porownanie_liczy_liczby_nie_napisy(a: str, b: str, znak: int) -> None:
    assert porownaj_wersje(a, b) == znak


def test_v4_numer_nieczytelny_to_wersja_nieczytelna(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.2.0")
    with pytest.raises(Odmowa) as blad:
        sprawdz_wersje(_k(conn, _config(tmp_path), _wydanie("najnowsze")), SprawdzWersje())
    assert blad.value.kod == "rdzen.wersja_nieczytelna"


def test_v5_awaria_sieci_to_wersja_nieznana(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.2.0")
    port = PortWydanGitHub(transport=httpx.MockTransport(_brak_sieci))
    with pytest.raises(Odmowa) as blad:
        sprawdz_wersje(_k(conn, _config(tmp_path), port), SprawdzWersje())
    assert blad.value.kod == "rdzen.wersja_nieznana"


@pytest.mark.parametrize(
    "adres",
    ["http://github.com/x", "https://example.com/maciejdrazkowski/eliczydlo/releases/tag/v0.10.0"],
    ids=["http", "obcy_host"],
)
def test_v6_adres_tylko_https_z_github(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adres: str
) -> None:
    _wersja_programu(monkeypatch, "0.9.0")
    with pytest.raises(Odmowa) as blad:
        sprawdz_wersje(_k(conn, _config(tmp_path), _wydanie("v0.10.0", adres)), SprawdzWersje())
    assert blad.value.kod == "rdzen.wersja_nieczytelna"


def test_v7_systemd_credentials_daje_zdanie_o_administratorze(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.9.0")
    config = _config(tmp_path, zrodlo="systemd-credentials")
    wynik = sprawdz_wersje(_k(conn, config, _wydanie("v0.10.0")), SprawdzWersje())
    assert wynik.co_dalej == CO_DALEJ_SERWER


def test_v8_dpapi_daje_zdanie_o_instalatorze(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wersja_programu(monkeypatch, "0.9.0")
    config = _config(tmp_path, zrodlo="dpapi")
    wynik = sprawdz_wersje(_k(conn, config, _wydanie("v0.10.0")), SprawdzWersje())
    assert wynik.co_dalej == CO_DALEJ_LOKALNIE


def test_port_czyta_numer_i_adres_z_odpowiedzi_github() -> None:
    def odpowiedz(zadanie: httpx.Request) -> httpx.Response:
        assert zadanie.headers["User-Agent"].startswith("eliczydlo/")
        return httpx.Response(200, json={"tag_name": "v0.10.0", "html_url": ADRES})

    port = PortWydanGitHub(transport=httpx.MockTransport(odpowiedz))
    assert port.najnowsze() == Wydanie(numer="v0.10.0", adres=ADRES)


def test_port_odpowiedz_bez_numeru_to_wersja_nieczytelna() -> None:
    port = PortWydanGitHub(transport=httpx.MockTransport(lambda zadanie: httpx.Response(200, json={"name": "x"})))
    with pytest.raises(Odmowa) as blad:
        port.najnowsze()
    assert blad.value.kod == "rdzen.wersja_nieczytelna"
