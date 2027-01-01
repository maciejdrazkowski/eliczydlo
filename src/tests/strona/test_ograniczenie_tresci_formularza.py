"""Treść bez Content-Length, która przekracza limit, kończy się odmową 413 także na trasach z formularzem.

Dane są fikcyjne. Sesja w testach to wpis w `app.state.sesje`, tak jak w szkielecie strony.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI, Form, Request
from fastapi.testclient import TestClient

from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import sciezka_nowej, sciezka_starej
from eliczydlo.strona.aplikacja import LIMIT_ZADANIA, utworz
from eliczydlo.strona.straze import Tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

ADRES = "http://127.0.0.1:43127"
CIASTKO = "eliczydlo_lokalna"
KLUCZ_SESJI = "klucz-sesji-testowej"
CSRF = "csrf-testowy"
FORMULARZ = {"Content-Type": "application/x-www-form-urlencoded"}
ZA_DUZE = "Wysłane dane są za duże. Nic nie zapisano."


def _ustawienia(katalog: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=ZoneInfo("Europe/Warsaw"))),
    )


def _srodowisko(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=ZoneInfo("Europe/Warsaw"))),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=tmp_path,
        baza=lambda config: sciezka_nowej(sciezka_starej(config)),
    )


def _tresc_za_duza() -> Iterator[bytes]:
    # Kawałki bez nagłówka Content-Length, bo wtedy limit wykrywa się dopiero podczas czytania.
    for _ in range(LIMIT_ZADANIA // 65536 + 2):
        yield b"a" * 65536


@pytest.fixture
def aplikacja_testowa(tmp_path: Path) -> FastAPI:
    app = utworz(_ustawienia(tmp_path), _srodowisko(tmp_path), ekrany=())

    @app.post("/formularz")
    def formularz(pole: str = Form("")) -> dict[str, str]:
        return {"pole": pole}

    @app.post("/reczny")
    async def reczny(request: Request) -> dict[str, str]:
        await request.form()
        return {"ok": "tak"}

    return app


@pytest.fixture
def klient(aplikacja_testowa: FastAPI) -> Iterator[TestClient]:
    with TestClient(aplikacja_testowa, base_url=ADRES, follow_redirects=False) as k:
        yield k


@pytest.fixture
def zalogowany(aplikacja_testowa: FastAPI) -> Iterator[TestClient]:
    sesje: dict[str, Tozsamosc] = aplikacja_testowa.state.sesje
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id="1122003017", csrf=CSRF)
    with TestClient(aplikacja_testowa, base_url=ADRES, follow_redirects=False) as k:
        k.cookies.set(CIASTKO, KLUCZ_SESJI, domain="127.0.0.1")
        yield k


def test_formularz_bez_content_length_za_duzy_daje_413_z_komunikatem(klient: TestClient) -> None:
    # Trasa z `Form()` czyta treść przed zależnościami, a FastAPI zamienia wyjątek czytania na 400.
    odp = klient.post("/formularz", content=_tresc_za_duza(), headers=FORMULARZ)

    assert odp.status_code == 413
    assert ZA_DUZE in odp.text
    assert odp.headers["content-security-policy"].startswith("default-src 'self'")


def test_reczny_formularz_bez_content_length_za_duzy_daje_413(zalogowany: TestClient) -> None:
    odp = zalogowany.post("/reczny", content=_tresc_za_duza(), headers={**FORMULARZ, "Origin": ADRES})

    assert odp.status_code == 413
    assert ZA_DUZE in odp.text
