"""Ekran osoby: formularz pokazuje zapisane dane, a zmiana jednego pola odsyła resztę bez kasowania.

Dane są fikcyjne. Formularz, zapis i trasy idą prawdziwą drogą strony. Atrapy dotykają tylko sesji, tożsamości i ramy,
tak jak w ekranie firmy.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from html import unescape
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import osoba, zapisz_osobe
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.strona import operacje
from eliczydlo.strona.dzialy import adres_operacji
from eliczydlo.strona.ekrany.wspolnicy import EKRAN_OSOBY
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ORIGIN = "http://127.0.0.1:43127"
ADRES_EKRANU = "/firma/osoby/wpis"
ADRES_ZAPISU = adres_operacji("rdzen.osoba_zapisz")
# Formularz operacji ma identyfikator `formularz-` i klucz operacji z kropkami zamienionymi na myślniki
FORMULARZ = "formularz-rdzen-osoba_zapisz"
PESEL = "85030700009"


def _pola_formularza(html: str) -> dict[str, str]:
    # Pola tak, jak przeglądarka je odeśle: tekst z `value`, zaznaczone radio i wybrana opcja listy
    poczatek = re.search(r'<form\b[^>]*id="' + FORMULARZ + r'"', html)
    assert poczatek is not None, "Brak formularza osoby na ekranie"
    koniec = html.index("</form>", poczatek.start())
    fragment = html[poczatek.start() : koniec]
    pola: dict[str, str] = {}
    for znacznik in re.findall(r"<input\b[^>]*>", fragment):
        nazwa = re.search(r'name="([^"]*)"', znacznik)
        if nazwa is None:
            continue
        typ = re.search(r'type="([^"]*)"', znacznik)
        if typ is not None and typ.group(1) in ("radio", "checkbox") and " checked" not in znacznik:
            continue
        wartosc = re.search(r'value="([^"]*)"', znacznik)
        pola[nazwa.group(1)] = unescape(wartosc.group(1)) if wartosc else ""
    for nazwa, tresc in re.findall(r'<select\b[^>]*name="([^"]*)"[^>]*>(.*?)</select>', fragment, re.DOTALL):
        wybrana = re.search(r'<option\b[^>]*value="([^"]*)"[^>]*\bselected\b', tresc)
        if wybrana is not None:
            pola[nazwa] = unescape(wybrana.group(1))
    return pola


def _klient(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Połączenie z bazą otwiera się w wątku obsługi żądania, jak w prawdziwej sesji, bo SQLite nie przechodzi między wątkami
    @contextmanager
    def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
        with closing(otworz(tmp_path / "eliczydlo.sqlite")) as polaczenie:
            yield replace(k, conn=polaczenie)

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
    monkeypatch.setattr(
        operacje,
        "dostep",
        lambda request: SimpleNamespace(
            config=tmp_path / "config.toml",
            baza=tmp_path / "eliczydlo.sqlite",
            tylko_odczyt=False,
            powod="",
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
        origin=ORIGIN,
        stan=None,
        zegar=k.zegar,
    )
    app = FastAPI()
    app.state.ustawienia = ust
    app.state.ekrany = (EKRAN_OSOBY,)
    app.state.rejestr = REJESTR
    operacje.podlacz_operacje(app, ust, sr)
    return TestClient(app)


@pytest.fixture
def zapisana_osoba(tmp_path: Path) -> tuple[Kontekst, int]:
    # Osoba z PESEL, urzędem i adresem. Data i płeć idą z numeru PESEL, więc nie podaje się ich tutaj.
    k = kontekst_testowy(baza_testowa(tmp_path / "eliczydlo.sqlite"))
    osoba_id = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Anna",
            nazwisko="Testowa",
            pesel=PESEL,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.OSOBA_WSPOLPRACUJACA,
            adres=Adres(None, None, None, None, "Długa", "5", None, "31-000"),
            kod_urzedu_skarbowego="1435",
        ),
    )
    return k, osoba_id


def test_formularz_pokazuje_zapisane_dane_i_zmiana_jednego_pola_odsyla_reszte(
    zapisana_osoba: tuple[Kontekst, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, osoba_id = zapisana_osoba
    klient = _klient(k, tmp_path, monkeypatch)

    dane = _pola_formularza(klient.get(f"{ADRES_EKRANU}?id={osoba_id}").text)
    # Formularz ma zapisane wartości, bo bez nich zmiana jednego pola skasowałaby resztę
    assert dane["pesel"] == PESEL
    assert dane["kod_urzedu_skarbowego"] == "1435"
    assert dane["adres.ulica"] == "Długa"

    dane["adres.ulica"] = "Nowa"
    klient.post(ADRES_ZAPISU, data=dane, headers={"Origin": ORIGIN})

    zapisana = osoba(k, osoba_id)
    assert zapisana.adres.ulica == "Nowa"
    assert zapisana.pesel == PESEL
    assert zapisana.kod_urzedu_skarbowego == "1435"


def test_pusta_wartosc_w_formularzu_nie_kasuje_zapisanej(
    zapisana_osoba: tuple[Kontekst, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Puste pole bez jawnego usunięcia nic nie kasuje, więc PESEL i urząd zostają po odesłaniu formularza
    k, osoba_id = zapisana_osoba
    klient = _klient(k, tmp_path, monkeypatch)

    dane = _pola_formularza(klient.get(f"{ADRES_EKRANU}?id={osoba_id}").text)
    dane["kod_urzedu_skarbowego"] = ""
    dane["adres.ulica"] = "Nowa"
    klient.post(ADRES_ZAPISU, data=dane, headers={"Origin": ORIGIN})

    zapisana = osoba(k, osoba_id)
    assert zapisana.kod_urzedu_skarbowego == "1435"
    assert zapisana.adres.ulica == "Nowa"
