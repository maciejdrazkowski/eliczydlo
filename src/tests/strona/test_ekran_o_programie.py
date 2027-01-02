"""Ekran O programie na stronie i trasa otwarcia folderu. Dane fikcyjne, baza i config są w katalogu testu.

Atrapy dotykają tylko sesji, tożsamości i ramy, tak jak w innych testach ekranów. Usługa czyta prawdziwy config.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import eliczydlo
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje, pliki
from eliczydlo.strona.ekrany.o_programie import EKRAN
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
SEKRET_HASLO = "TAJNE-haslo-123"
SEKRET_KLUCZ = "TAJNY-klucz-456"
ADRES_EKRANU = "/o-programie"


def _baza(katalog: Path) -> sqlite3.Connection:
    # Pusta baza po VACUUM, żeby plik istniał na dysku i miał stronę
    sciezka = katalog / "eliczydlo.sqlite"
    conn = sqlite3.connect(sciezka)
    conn.execute("CREATE TABLE tymczasowa(x)")
    conn.execute("DROP TABLE tymczasowa")
    conn.commit()
    conn.execute("VACUUM")
    conn.commit()
    return conn


def _config(katalog: Path, zrodlo: str) -> Path:
    tresc = (
        '[firma]\nnazwa = "Firma testowa"\n\n'
        f'[sekrety]\nzrodlo = "{zrodlo}"\n\n'
        f'[sekrety.dane]\nhaslo = "{SEKRET_HASLO}"\nklucz = "{SEKRET_KLUCZ}"\n'
    )
    plik = katalog / "config.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


class Strona:
    def __init__(self, klient: TestClient, otwarte: list[Path]) -> None:
        self.klient = klient
        self.otwarte = otwarte


@pytest.fixture
def zbuduj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[Tryb, str], Strona]:
    def _zbuduj(tryb: Tryb, zrodlo: str) -> Strona:
        conn = _baza(tmp_path)
        config = _config(tmp_path, zrodlo)
        k: Kontekst = replace(kontekst_testowy(conn), config=config, zegar=ZEGAR)
        otwarte: list[Path] = []

        # Połączenie otwiera się w wątku obsługi żądania, jak w prawdziwej sesji, bo SQLite nie przechodzi między wątkami
        @contextmanager
        def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
            with closing(otworz(tmp_path / "eliczydlo.sqlite")) as polaczenie:
                yield replace(k, conn=polaczenie)

        @contextmanager
        def firma_falszywa(request: object) -> Iterator[Kontekst]:
            with closing(otworz(tmp_path / "eliczydlo.sqlite")) as polaczenie:
                yield replace(k, conn=polaczenie)

        monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
        monkeypatch.setattr(
            operacje,
            "dostep",
            lambda request: SimpleNamespace(config=config, baza=tmp_path / "eliczydlo.sqlite", tylko_odczyt=False, powod=""),
        )
        monkeypatch.setattr(operacje, "firmy", lambda ust: ())
        monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
        monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
        monkeypatch.setattr(pliki, "_firma", firma_falszywa)
        monkeypatch.setattr(pliki, "_otworz_w_systemie", otwarte.append)

        sr = Srodowisko(
            rejestr=REJESTR,
            zegar=ZEGAR,
            porty=lambda cfg: atrapy_portow(),
            nowe_id=lambda: ID,
            katalog_danych=tmp_path,
            baza=baza_firmy,
        )
        ust = UstawieniaStrony(
            tryb=tryb,
            rejestr=Path("podmioty.toml"),
            config=None,
            origin="http://127.0.0.1:43127",
            stan=None,
            zegar=ZEGAR,
        )
        app = FastAPI()
        app.state.ustawienia = ust
        app.state.ekrany = (EKRAN,)
        app.state.rejestr = REJESTR
        operacje.podlacz_operacje(app, ust, sr)
        pliki.podlacz_pliki(app)
        return Strona(TestClient(app), otwarte)

    return _zbuduj


def test_lokalnie_ekran_pokazuje_wersje_i_trzy_foldery(zbuduj: Callable[[Tryb, str], Strona]) -> None:
    s = zbuduj(Tryb.LOKALNY, "secret-service")
    odpowiedz = s.klient.get(ADRES_EKRANU)
    assert odpowiedz.status_code == 200
    html = odpowiedz.text
    assert "Wersja" in html
    assert eliczydlo.__version__ in html
    assert "Otwórz folder bazy" in html
    assert "Otwórz folder ustawień" in html
    assert "Otwórz folder logów" in html
    assert "data-kopiuj" in html


def test_serwer_pokazuje_sam_tekst_bez_otwierania(zbuduj: Callable[[Tryb, str], Strona]) -> None:
    s = zbuduj(Tryb.SERWER, "systemd-credentials")
    odpowiedz = s.klient.get(ADRES_EKRANU)
    assert odpowiedz.status_code == 200
    html = odpowiedz.text
    assert "dziennik systemowy (journalctl)" in html
    assert "Otwórz folder" not in html


def test_haslo_i_klucz_nie_trafiaja_na_strone(zbuduj: Callable[[Tryb, str], Strona]) -> None:
    for tryb, zrodlo in ((Tryb.LOKALNY, "secret-service"), (Tryb.SERWER, "systemd-credentials")):
        html = zbuduj(tryb, zrodlo).klient.get(ADRES_EKRANU).text
        assert SEKRET_HASLO not in html
        assert SEKRET_KLUCZ not in html


def test_trasa_otwiera_folder_bazy_lokalnie(zbuduj: Callable[[Tryb, str], Strona], tmp_path: Path) -> None:
    s = zbuduj(Tryb.LOKALNY, "secret-service")
    odpowiedz = s.klient.post("/o-programie/otworz/dane")
    assert odpowiedz.status_code == 204
    assert s.otwarte == [tmp_path]


def test_trasa_w_trybie_serwera_to_404(zbuduj: Callable[[Tryb, str], Strona]) -> None:
    s = zbuduj(Tryb.SERWER, "systemd-credentials")
    assert s.klient.post("/o-programie/otworz/dane").status_code == 404
    assert s.otwarte == []


def test_nieznane_miejsce_to_404_i_nic_sie_nie_otwiera(zbuduj: Callable[[Tryb, str], Strona]) -> None:
    s = zbuduj(Tryb.LOKALNY, "secret-service")
    assert s.klient.post("/o-programie/otworz/etc").status_code == 404
    assert s.otwarte == []
