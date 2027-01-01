"""Straż firmy obejmuje każdą trasę, która otwiera bazę firmy z sesji, i `dostep` wskazuje plik, który otwiera sesja.

Dane są fikcyjne. Rejestr i configi powstają w katalogu tymczasowym.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, NAZWA_ZNACZNIKA
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.ekrany import Ekran
from eliczydlo.strona.firmy import dostep
from eliczydlo.strona.lokalna import SesjeLokalne
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji

# Poprawna suma kontrolna NIP-u, bo rejestr trzyma NIP jako klucz firmy.
NIP_A = "1122004005"
ADRES = "http://127.0.0.1:43127"


def _ustawienia(katalog: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=Zegar(),
    )


def _zapytanie(ust: UstawieniaStrony, firma_id: str) -> Request:
    aplikacja = FastAPI()
    aplikacja.state.ustawienia = ust
    stan: dict[str, object] = {"tozsamosc": Tozsamosc(osoba="jan", firma_id=firma_id, csrf="token")}
    return Request({"type": "http", "app": aplikacja, "state": stan, "session": {}})


def _dodaj_firme(ust: UstawieniaStrony, katalog: Path, stan: str) -> WpisFirmy:
    """Zakłada firmę o podanym stanie plików i dopisuje ją do rejestru."""
    dom = katalog / NIP_A
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text(f'[firma]\nnip = "{NIP_A}"\n[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    stara = dom / "eliczydlo.db"
    nowa = dom / NAZWA_NOWEJ_BAZY
    if stan == "STARA":
        stara.write_bytes(b"")
    elif stan == "NOWA_AKTUALNA":
        conn = otworz(nowa)
        try:
            migruj(conn, teraz=datetime(2026, 12, 31, 12, tzinfo=UTC))
        finally:
            conn.close()
    elif stan == "ZAGUBIONA":
        (dom / NAZWA_ZNACZNIKA).write_text('{"stan": "przelaczono"}', encoding="utf-8")
    elif stan != "BRAK":
        raise ValueError(stan)
    wpis = WpisFirmy(id=NIP_A, nazwa=f"Firma {NIP_A}", config=config.resolve())
    dopisz_firme(ust.rejestr, wpis)
    return wpis


def _ok(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


def _widok_nieuzyty(_kontekst: object, _stan: object) -> object:
    raise AssertionError("Widok ekranu nie powinien się wykonywać w tych testach.")


# Ekran daje straży adres ekranu, a trasa pod tym adresem jest zastępcza i niczego nie czyta.
_EKRAN = Ekran(adres="/pcc/czynnosc", nazwa="pcc", operacje=("pcc",), widok=_widok_nieuzyty)


def _klient(ust: UstawieniaStrony, firma_id: str) -> TestClient:
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    # Ekrany i trasy bez bazy dokłada się tu, bo rejestr bez modułów nie zasila ekranów
    app.state.ekrany = (_EKRAN,)
    app.add_api_route("/pcc/czynnosc", _ok, methods=["GET"])
    app.add_api_route("/wykonania", _ok, methods=["GET"])
    klucz = SesjeLokalne(cast("dict[str, Tozsamosc]", app.state.sesje)).otworz("Anna Testowa", firma_id)
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), klucz, domain="127.0.0.1")
    return klient


@pytest.mark.parametrize("sciezka", ["/pcc/czynnosc", "/wykonania", "/pliki/wszystkie"])
def test_trasa_bazy_przy_firmie_starej_wraca_na_nowe_ksiegi(tmp_path: Path, sciezka: str) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, "STARA")
    odpowiedz = _klient(ust, NIP_A).get(sciezka)
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/firmy/{NIP_A}/nowe-ksiegi"


@pytest.mark.parametrize("stan", ["ZAGUBIONA", "BRAK"])
def test_trasa_ekranu_przy_firmie_bez_pliku_wraca_na_awarie(tmp_path: Path, stan: str) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, stan)
    odpowiedz = _klient(ust, NIP_A).get("/pcc/czynnosc")
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == f"/firmy/{NIP_A}/awaria"


def test_trasa_ekranu_przy_firmie_nowej_przechodzi(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, "NOWA_AKTUALNA")
    odpowiedz = _klient(ust, NIP_A).get("/pcc/czynnosc")
    assert odpowiedz.status_code == 200


def test_trasa_ekranu_bez_firmy_w_sesji_wraca_na_liste_firm(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, "NOWA_AKTUALNA")
    odpowiedz = _klient(ust, "").get("/pcc/czynnosc")
    assert odpowiedz.status_code == 303
    assert odpowiedz.headers["location"] == "/firmy"


@pytest.mark.parametrize("stan", ["STARA", "ZAGUBIONA", "BRAK", "NOWA_AKTUALNA"])
def test_dostep_wskazuje_plik_ktory_otwiera_sesja(tmp_path: Path, stan: str) -> None:
    # Dla każdego stanu `dostep` i sesja (`sr.baza`) mają ten sam plik. Wcześniej dla STARA, ZAGUBIONA i BRAK
    # `dostep` wskazywał stary plik, a zapis z sesji szedł do nowego.
    ust = _ustawienia(tmp_path)
    _dodaj_firme(ust, tmp_path, stan)
    wynik = dostep(_zapytanie(ust, NIP_A))
    sr = srodowisko_bez_operacji(tmp_path)
    assert wynik.baza == sr.baza(wynik.config)
    assert wynik.baza == tmp_path.resolve() / NIP_A / NAZWA_NOWEJ_BAZY
