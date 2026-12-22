"""DataWytworzeniaJPK w JPK_V7M to UTC z końcówką Z, także przy zegarze w Europe/Warsaw.

Skutek sprawdzamy w bajtach XML, który idzie do urzędu. Zima i lato to dwa
różne przesunięcia (CET i CEST), więc test wyłapuje zarówno brak przeliczenia
na UTC, jak i stałe przesunięcie.
"""

from __future__ import annotations

import time
from datetime import datetime

import pytest
from lxml import etree

from decimal import Decimal
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import zegar
from eliczydlo.jpk import v7m
from tests.test_jpk_v7m import _OKRES, _zapisz_config

_NS_GLOWNA = "http://crd.gov.pl/wzor/2025/12/19/14090/"


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def strefa_warszawa(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("system bez time.tzset")
    monkeypatch.setenv("TZ", "Europe/Warsaw")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _wytworzenie_w_xml(xml_bytes: bytes) -> str:
    drzewo = etree.fromstring(xml_bytes)
    return drzewo.find(f".//{{{_NS_GLOWNA}}}DataWytworzeniaJPK").text


def test_zima_czas_podany_naiwnie_w_xml_to_utc(conn, cfg, strefa_warszawa):
    # 8:00 czasu warszawskiego w listopadzie (CET, UTC+1) to 7:00 w UTC.
    _zapisz_nadwyzke_otwarcia_testu(conn, _OKRES, Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert _wytworzenie_w_xml(wynik.xml_bytes) == "2026-11-20T07:00:00Z"


def test_lato_czas_podany_naiwnie_w_xml_to_utc(conn, cfg, strefa_warszawa):
    # 8:00 czasu warszawskiego w lipcu (CEST, UTC+2) to 6:00 w UTC.
    _zapisz_nadwyzke_otwarcia_testu(conn, _OKRES, Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 7, 20, 8, 0, 0))
    assert _wytworzenie_w_xml(wynik.xml_bytes) == "2026-07-20T06:00:00Z"


def test_zegar_programu_zasila_xml_w_utc_zima_i_lato(conn, cfg, strefa_warszawa, monkeypatch):
    # Bez jawnego `data_wytworzenia` generator bierze czas z `core.zegar.teraz`.
    # Ten sam zegar, dwa momenty: zima i lato.
    for czas_zegara, oczekiwane in (
        (datetime(2026, 11, 20, 8, 0, 0), "2026-11-20T07:00:00Z"),
        (datetime(2026, 7, 20, 8, 0, 0), "2026-07-20T06:00:00Z"),
    ):
        monkeypatch.setattr(zegar, "teraz", lambda czas=czas_zegara: czas)
        _zapisz_nadwyzke_otwarcia_testu(conn, _OKRES, Decimal("0"))
        wynik = v7m.generuj(conn, cfg, _OKRES)
        assert _wytworzenie_w_xml(wynik.xml_bytes) == oczekiwane
