"""Wykonanie, które mogło zapisać skutek, pokazuje swoją uwagę zamiast „Ta wysyłka już trwa”. Dane fikcyjne."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import _UWAGA_SKUTEK_MOGL, Wykonanie, Zlecenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.strona import operacje
from eliczydlo.strona.odmowy import status_odmowy
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
SKROT = "skrot-podgladu-1"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=WARSZAWA))


@dataclass(frozen=True, slots=True)
class Wplata:
    kwota: str


@dataclass(frozen=True, slots=True)
class Zapisana:
    id: int


def _wplac(k: Kontekst, d: Wplata) -> Zapisana:
    return Zapisana(id=7)


WPLATA = Operacja(
    klucz="bank.wplata_potw",
    nazwa="Wpłata",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje wpłatę.",
    polecenie=Wplata,
    wykonaj=_wplac,
    pola=(PoleWejscia("kwota", "Kwota"),),
    wynik=WynikKarta(lambda w: "Zapisano wpłatę."),
    cofniecie="Wpłatę cofniesz stornem.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda k, d: None,
        pytanie=lambda p: "Zapisać wpłatę?",
        dane=(KolumnaWyniku("kwota", "Kwota"),),
        przycisk="Zapisz wpłatę",
    ),
)
MODUL = SimpleNamespace(OPERACJE=(WPLATA,))


def _wykonanie(uwagi: tuple[str, ...]) -> Wykonanie[object]:
    return Wykonanie(
        id_polecenia=ID,
        operacja=WPLATA.klucz,
        stan=StanWykonania.W_TOKU,
        wynik=None,
        odmowa=None,
        powtorka=False,
        uwagi=uwagi,
    )


@pytest.fixture
def strona(monkeypatch: pytest.MonkeyPatch) -> None:
    k = cast(Kontekst, SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(na_dzien=lambda dzien: None)))

    @contextmanager
    def sesja_falszywa(
        sr: Srodowisko, config: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object
    ) -> Iterator[Kontekst]:
        yield k

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(config=Path("config.toml"), baza=Path("baza.sqlite"), tylko_odczyt=False, powod=""),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    # Wykonanie i podgląd idą do usług; tu nie ma zapisanego wyniku, a podgląd ma skrót zgodny z formularzem
    monkeypatch.setattr(operacje, "stan", lambda k, op, id_: None)
    monkeypatch.setattr(
        operacje, "przygotuj", lambda sr, config, wykonawca, op, wejscie: SimpleNamespace(skrot=SKROT, przepisz="", podglad=None)
    )


def _odmowa(request: object, wyjatek: Exception) -> object:
    from fastapi.responses import HTMLResponse

    assert isinstance(wyjatek, Odmowa)
    return HTMLResponse(wyjatek.komunikat, status_code=status_odmowy(wyjatek.opis()))


def _klient(tmp: Path) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(Odmowa, _odmowa)
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=ZEGAR,
    )
    app.state.ustawienia = ust
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(MODUL,)),
        zegar=ZEGAR,
        porty=lambda config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp,
        baza=baza_firmy,
    )
    app.state.ekrany = ()
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app, follow_redirects=False)


def _wykonaj(tmp: Path) -> str:
    odpowiedz = _klient(tmp).post(
        "/op/bank/wplata_potw/wykonaj",
        data={"csrf": CSRF, "id_polecenia": ID, "dane": '{"kwota": "100"}', "skrot_podgladu": SKROT},
    )
    return odpowiedz.text


def test_wykonanie_z_uwaga_o_mozliwym_skutku_pokazuje_te_uwage(
    strona: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(operacje, "wykonaj", lambda sr, z: _wykonanie((_UWAGA_SKUTEK_MOGL,)))
    tekst = _wykonaj(tmp_path)
    assert _UWAGA_SKUTEK_MOGL in tekst
    assert "Ta wysyłka już trwa" not in tekst


def test_wykonanie_w_toku_bez_uwagi_nadal_mowi_ze_wysylka_trwa(
    strona: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(operacje, "wykonaj", lambda sr, z: _wykonanie(()))
    assert "Ta wysyłka już trwa." in _wykonaj(tmp_path)
