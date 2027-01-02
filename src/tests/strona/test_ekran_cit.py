"""Ekrany CIT „Koszty samochodu” i „Zagraniczne jednostki kontrolowane”: są w menu spółki, nie ma ich w JDG i się otwierają.

Menu idzie prawdziwym rejestrem i prawdziwymi ekranami. Strona idzie prawdziwą drogą TestClient z bazą testową, a sesja,
tożsamość i rama są podmienione, tak jak w innych testach ekranów. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.dzialy import pozycje
from eliczydlo.strona.ekrany import EKRANY
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
DZIEN = date(2026, 12, 31)
ADRES_SAMOCHODU = "/cit/samochod"
ADRES_CFC = "/cit/cfc"
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _kontekst_menu(cechy: Cechy) -> Kontekst:
    # Menu czyta tylko formę firmy i zegar, a operacje bez warunku nie dotykają bazy
    firma = Firma(id="1", nazwa="Firma testowa", okresy=(OkresCech(Okno(date(2020, 1, 1), None), cechy),))
    zegar = Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    return cast(
        "Kontekst",
        SimpleNamespace(firma=firma, zegar=zegar, config=Path("brak-configu.toml"), conn=None),
    )


@pytest.mark.parametrize("adres", [ADRES_SAMOCHODU, ADRES_CFC])
def test_ekran_cit_w_menu_spolki(adres: str) -> None:
    wpisy = [p for p in pozycje(_kontekst_menu(SPOLKA_CIT), DZIEN, REJESTR, EKRANY) if p.adres == adres]
    assert len(wpisy) == 1
    assert wpisy[0].grupa == "CIT"
    assert wpisy[0].stan is Stan.LICZY


@pytest.mark.parametrize("adres", [ADRES_SAMOCHODU, ADRES_CFC])
def test_ekran_cit_nie_ma_w_menu_jdg(adres: str) -> None:
    # Warunek spółki w `dostepnosc` chowa pozycję zamiast pokazywać ją bez działania
    assert all(p.adres != adres for p in pozycje(_kontekst_menu(JDG), DZIEN, REJESTR, EKRANY))


def _kontekst_strony(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Kontekst:
    conn = baza_testowa(tmp_path / "ekran.sqlite")
    firma = Firma(
        id="spolka-cit",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(date(2020, 1, 1), None), cechy=SPOLKA_CIT),),
    )
    zegar = Zegar(datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma, zegar=zegar)
    # Lista CFC liczy rok podatkowy, więc rok 2026 musi być otwarty
    ksiegi_usluga.otworz_okres(
        k,
        OtworzOkres("2026", date(2026, 1, 1), date(2026, 12, 31), RodzajOkresu.ZWYKLY, None, None),
    )
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=date(2026, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )
    return k


def _klient(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Sesja, tożsamość, lista firm i rama są podmienione, a formularze i listy idą prawdziwą drogą strony
    @contextmanager
    def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        yield k

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(
            config=tmp_path / "config.toml", baza=tmp_path / "ekran.sqlite", tylko_odczyt=False, powod=""
        ),
    )
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)

    sr = Srodowisko(
        rejestr=REJESTR,
        zegar=k.zegar,
        porty=lambda cfg: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=k.zegar,
    )
    app = FastAPI()
    app.state.ustawienia = ust
    app.state.ekrany = EKRANY
    app.state.rejestr = REJESTR
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


def test_ekran_koszty_samochodu_sie_otwiera(przepisy: ZbiorPrzepisow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst_strony(tmp_path, przepisy)
    html = _klient(k, tmp_path, monkeypatch).get(ADRES_SAMOCHODU).text
    assert "Koszty samochodu" in html
    assert 'action="/op/cit/samochod_koszt_dodaj"' in html
    assert 'action="/op/cit/samochod_dowod_zapisz"' in html


def test_ekran_cfc_sie_otwiera_z_uwaga_o_ciaglosci(przepisy: ZbiorPrzepisow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst_strony(tmp_path, przepisy)
    html = _klient(k, tmp_path, monkeypatch).get(ADRES_CFC).text
    assert "Zagraniczne jednostki kontrolowane" in html
    assert 'action="/op/cit/cfc_zapisz"' in html
    assert 'action="/op/cit/cfc_termin_rejestrow"' in html
    # Zmiana nazwy przerywa ciągłość, a ekran o tym mówi wprost, bo program tego nie zgaduje
    assert "Po zmianie nazwy program nie uznaje wcześniejszych lat" in html
