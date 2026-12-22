"""DataWytworzeniaJPK w JPK_V7K to UTC z końcówką Z, a zegar programu idzie przez `core.zegar`.

Skutek sprawdzamy w bajtach XML, który idzie do urzędu. Zegar podmieniamy w
`core.zegar.teraz` (ten sam punkt wejścia, którego używa JPK_V7M), a strefę
ustawiamy na Europe/Warsaw. Zima i lato to dwa różne przesunięcia (CET i CEST),
więc test wyłapuje brak przeliczenia na UTC, stałe przesunięcie i sytuację,
w której generator ignoruje zegar programu i bierze czas z innego źródła.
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
from eliczydlo.jpk import v7k
from eliczydlo.rejestr_vat import model as rv
from tests.test_jpk_v7k import _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_NS_GLOWNA = "http://crd.gov.pl/wzor/2025/12/19/14089/"
_OKRES = "2026-10"


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    # Limit VAT roku 2026 wymaga potwierdzonego kursu (art. 2 pkt 25 ustawy o VAT): 2 000 000 euro × 4,2000 = 8 400 000 zł.
    polaczenie.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2026, '2025-10-01', '4.2000', '193/A/NBP/2025', '2025-10-01')"
    )
    polaczenie.commit()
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


def test_zegar_programu_zasila_xml_v7k_w_utc_zima_i_lato(conn, cfg, strefa_warszawa, monkeypatch):
    # Bez jawnego `data_wytworzenia` generator bierze czas z `core.zegar.teraz`.
    # 8:00 czasu warszawskiego w styczniu (CET, UTC+1) to 7:00 UTC,
    # w lipcu (CEST, UTC+2) to 6:00 UTC.
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)
    for czas_zegara, oczekiwane in (
        (datetime(2027, 1, 20, 8, 0, 0), "2027-01-20T07:00:00Z"),
        (datetime(2027, 7, 20, 8, 0, 0), "2027-07-20T06:00:00Z"),
    ):
        monkeypatch.setattr(zegar, "teraz", lambda czas=czas_zegara: czas)
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        wynik = v7k.generuj(conn, cfg, _OKRES)
        assert _wytworzenie_w_xml(wynik.xml_bytes) == oczekiwane
