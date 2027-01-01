"""Zapis haseł: hasło idzie do portfela albo do wpisu DPAPI, a jawna treść nie trafia do bazy, dziennika ani wyniku.

Portfel (`secret-tool`) jest atrapą, a config i baza leżą w katalogu tymczasowym. Hasła są fikcyjne.
Testy P1 do P7 idą w kolejności punktów przyjęcia z opisu kroku.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.baza import wstaw_podmiot
from eliczydlo.moduly.rdzen.dane_haslo import RodzajHasla, ZapiszHaslo
from eliczydlo.moduly.rdzen.operacje_haslo import OPERACJE_HASLO
from eliczydlo.moduly.rdzen.usluga_haslo import zapisz_haslo
from eliczydlo.operacje.wykonanie import _dane_json
from eliczydlo.sekrety import dpapi, secret_service
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, ZEGAR_TESTOWY, baza_testowa, kontekst_testowy

NIP = "1122003017"


class Portfel:
    """Atrapa `secret-tool`: zapamiętuje wpisy pod nazwą z ostatniego argumentu, tak jak portfel."""

    def __init__(self) -> None:
        self.wpisy: dict[str, str] = {}
        self.argumenty: list[list[str]] = []

    def __call__(self, argv: list[str], **opcje: object) -> subprocess.CompletedProcess[str]:
        self.argumenty.append(argv)
        nazwa = argv[-1]
        if argv[1] == "store":
            wejscie = opcje["input"]
            assert isinstance(wejscie, str)
            self.wpisy[nazwa] = wejscie
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout=self.wpisy.get(nazwa, ""), stderr="")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "hasla.sqlite")
    with transakcja(polaczenie):
        wstaw_podmiot(polaczenie, NIP, date(2026, 1, 1), ZEGAR_TESTOWY.teraz())
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def portfel(monkeypatch: pytest.MonkeyPatch) -> Portfel:
    atrapa = Portfel()
    monkeypatch.setattr(secret_service.subprocess, "run", atrapa)
    return atrapa


def _kontekst(conn: sqlite3.Connection, tmp_path: Path, zrodlo: str) -> Kontekst:
    config = tmp_path / "config.toml"
    config.write_text(f'[sekrety]\nzrodlo = "{zrodlo}"\n', encoding="utf-8")
    return replace(kontekst_testowy(conn), config=config)


def _zawartosc_bazy(conn: sqlite3.Connection) -> str:
    return "\n".join(conn.iterdump())


# P1: secret-service, P12_TEST: zapis pod haslo_p12_test i pusty wpis.
def test_p1_portfel_p12_test_zapisuje_pod_haslo_p12_test_i_pusty_wpis(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel
) -> None:
    wynik = zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.P12_TEST, "Tajne-P1"))
    assert portfel.wpisy == {"haslo_p12_test": "Tajne-P1"}
    assert (wynik.zapisano, wynik.wpis) == (True, "")
    assert "Tajne-P1" not in repr(wynik)


# P2: dpapi, P12_PROD: wpis zawiera szyfrogram, nie hasło.
def test_p2_dpapi_p12_prod_wpis_zawiera_szyfrogram_a_nie_haslo(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    przekazane: list[str] = []

    def atrapa_dpapi(wartosc: str) -> str:
        przekazane.append(wartosc)
        return "SZYFROGRAM-FIKCYJNY"

    monkeypatch.setattr(dpapi, "zaszyfruj", atrapa_dpapi)
    wynik = zapisz_haslo(_kontekst(conn, tmp_path, "dpapi"), ZapiszHaslo(RodzajHasla.P12_PROD, "Tajne-P2"))
    assert przekazane == ["Tajne-P2"]
    assert wynik.wpis == 'haslo_p12_prod_dpapi = "SZYFROGRAM-FIKCYJNY"'
    assert "Tajne-P2" not in wynik.wpis
    assert wynik.zapisano is False


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI szyfruje tylko na Windows")
def test_p2_dpapi_na_windows_szyfrogram_odszyfrowuje_sie_do_hasla(conn: sqlite3.Connection, tmp_path: Path) -> None:
    wynik = zapisz_haslo(_kontekst(conn, tmp_path, "dpapi"), ZapiszHaslo(RodzajHasla.P12_PROD, "Tajne-P2"))
    szyfrogram = wynik.wpis.split('"')[1]
    assert "Tajne-P2" not in wynik.wpis
    assert dpapi.odszyfruj(szyfrogram) == "Tajne-P2".encode("utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="Odmowa DPAPI dotyczy systemów innych niż Windows")
def test_dpapi_poza_windows_odmawia_bez_wpisu_i_bez_hasla(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_haslo(_kontekst(conn, tmp_path, "dpapi"), ZapiszHaslo(RodzajHasla.P12_PROD, "Tajne-P2"))
    assert blad.value.kod == "sekrety.dpapi_nie_windows"
    assert "Tajne-P2" not in blad.value.komunikat
    assert wpisy_polecenia(conn, ID_POLECENIA_TESTOWY) == ()


# P3: systemd-credentials: odmowa rdzen.haslo_serwer, bez pola i bez dotykania portfela.
def test_p3_systemd_credentials_odmawia_haslo_serwer(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel
) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_haslo(
            _kontekst(conn, tmp_path, "systemd-credentials"), ZapiszHaslo(RodzajHasla.P12_TEST, "Tajne-P3")
        )
    assert (blad.value.kod, blad.value.pole) == ("rdzen.haslo_serwer", None)
    assert portfel.argumenty == []
    assert wpisy_polecenia(conn, ID_POLECENIA_TESTOWY) == ()


# P4: puste hasło: odmowa z polem haslo, zanim portfel zostanie dotknięty.
def test_p4_puste_haslo_odmawia_przed_portfelem(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel
) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.P12_TEST, ""))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.haslo_puste", "haslo")
    assert portfel.argumenty == []


# P5: SMTP, zażółć: zapis pod haslo_smtp, odczyt oddaje te same znaki, w dzienniku i logu nie ma treści.
def test_p5_smtp_zazolc_zapis_pod_haslo_smtp_odczyt_oddaje_te_same_znaki(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel, caplog: pytest.LogCaptureFixture
) -> None:
    wynik = zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.SMTP, "zażółć"))
    assert portfel.wpisy == {"haslo_smtp": "zażółć"}
    assert secret_service.odczytaj(NIP, "haslo_smtp") == "zażółć"
    assert wynik.wpis == ""
    assert "zażółć" not in caplog.text
    assert "zażółć" not in _zawartosc_bazy(conn)


# P6: P12_DEMO, zażółć: zapis pod haslo_p12_demo.
def test_p6_p12_demo_zazolc_zapisuje_pod_haslo_p12_demo(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel
) -> None:
    zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.P12_DEMO, "zażółć"))
    assert portfel.wpisy == {"haslo_p12_demo": "zażółć"}


# P7: SMTP, abc 123: zapis i odczyt zachowują spację.
def test_p7_smtp_abc_123_zachowuje_spacje(conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel) -> None:
    zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.SMTP, "abc 123"))
    assert portfel.wpisy == {"haslo_smtp": "abc 123"}
    assert secret_service.odczytaj(NIP, "haslo_smtp") == "abc 123"


def test_zapis_hasla_idzie_do_dziennika_z_rodzajem_bez_tresci(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel
) -> None:
    zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.SMTP, "zażółć"))
    wpisy = wpisy_polecenia(conn, ID_POLECENIA_TESTOWY)
    assert len(wpisy) == 1
    assert (wpisy[0].operacja, wpisy[0].tabela, wpisy[0].wiersz_id, wpisy[0].przed_json) == (
        "rdzen.haslo_zapisz",
        "podmiot",
        1,
        None,
    )
    assert wpisy[0].po_json is not None
    assert json.loads(wpisy[0].po_json) == "SMTP"


def test_kolumna_dane_json_wykonania_nie_niesie_hasla() -> None:
    # Ta kolumna zapisuje się w `wykonanie_operacji`, więc pole poufne musi odpaść już przy budowie wiersza.
    op = next(o for o in OPERACJE_HASLO if o.klucz == "rdzen.haslo_zapisz")
    assert "zażółć" not in _dane_json(op, ZapiszHaslo(RodzajHasla.SMTP, "zażółć"))


def test_blad_portfela_nie_zostawia_wpisu_w_dzienniku(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def brak_programu(_argv: list[str], **_opcje: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("secret-tool")

    monkeypatch.setattr(secret_service.subprocess, "run", brak_programu)
    with pytest.raises(Odmowa) as blad:
        zapisz_haslo(_kontekst(conn, tmp_path, "secret-service"), ZapiszHaslo(RodzajHasla.P12_TEST, "Tajne"))
    assert blad.value.kod == "sekrety.brak_programu"
    assert wpisy_polecenia(conn, ID_POLECENIA_TESTOWY) == ()


def test_brak_zrodla_w_configu_odmawia_bez_portfela(
    conn: sqlite3.Connection, tmp_path: Path, portfel: Portfel
) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnazwa = "Firma testowa"\n', encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        zapisz_haslo(replace(kontekst_testowy(conn), config=config), ZapiszHaslo(RodzajHasla.P12_TEST, "Tajne"))
    assert blad.value.kod == "sekrety.zrodlo_nieznane"
    assert portfel.argumenty == []
