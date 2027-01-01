"""Firmy w sesji (krok 3): configi do zadań, config zadania, 409 i lista firm bez kontroli bazy.

Dane są fikcyjne. Bazy firm powstają w katalogu tymczasowym z prawdziwą migracją.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, NAZWA_ZNACZNIKA, sciezka_nowej, sciezka_starej
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.firmy import config_zadania, configi_do_zadan
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

ADRES = "http://127.0.0.1:43127"
KLUCZ_SESJI = "klucz-sesji-firm"
CSRF = "c" * 32
CHWILA = datetime(2027, 1, 10, 12, 0, tzinfo=ZoneInfo("Europe/Warsaw"))
NIP_A = "1122004005"
NIP_B = "1234563218"
NIP_C = "1122003017"


def _ustawienia(tmp_path: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=Zegar(staly=CHWILA),
    )


def _srodowisko(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=tmp_path,
        baza=lambda config: sciezka_nowej(sciezka_starej(config)),
    )


def _firma(tmp_path: Path, nip: str, stan: str) -> WpisFirmy:
    """Firma w rejestrze w stanie NOWA (z migrowaną bazą), STARA albo ZAGUBIONA."""
    dom = tmp_path / nip
    dom.mkdir()
    config = dom / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "stara.sqlite"\n', encoding="utf-8")
    if stan == "NOWA":
        conn = otworz(dom / NAZWA_NOWEJ_BAZY)
        try:
            migruj(conn, teraz=CHWILA)
        finally:
            conn.close()
    elif stan == "STARA":
        (dom / "stara.sqlite").write_bytes(b"stara")
    elif stan == "ZAGUBIONA":
        (dom / NAZWA_ZNACZNIKA).write_text('{"stan": "przelaczono"}', encoding="utf-8")
    wpis = WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=config.resolve())
    dopisz_firme(tmp_path / "podmioty.toml", wpis)
    return wpis


def _aplikacja(tmp_path: Path) -> FastAPI:
    app = utworz(_ustawienia(tmp_path), _srodowisko(tmp_path), ekrany=())

    @app.get("/op/test/config")
    def config_firmy(request: Request) -> JSONResponse:
        # Trasa operacji w teście: oddaje config, na który wskazuje sesja w chwili zlecenia
        return JSONResponse({"config": str(config_zadania(request))})

    @app.post("/op/rdzen/kopia_sprawdz_plik")
    def kopia_sprawdz_plik() -> JSONResponse:
        # Trasa operacji w teście: straż firmy ją przepuszcza albo przekierowuje, zanim cokolwiek zrobi
        return JSONResponse({"ok": "tak"})

    @app.post("/op/rdzen/inna")
    def inna_operacja() -> JSONResponse:
        return JSONResponse({"ok": "tak"})

    return app


def _klient(app: FastAPI, firma_id: str = "") -> TestClient:
    sesje = cast("dict[str, Tozsamosc]", app.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _token_firmy(klient: TestClient) -> str:
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    dopasowanie = re.search(r'name="csrf" value="([^"]+)"', odpowiedz.text)
    assert dopasowanie is not None
    return dopasowanie.group(1)


def test_firma_dopisana_w_trakcie_pracy_jest_w_configi_bez_restartu(tmp_path: Path) -> None:
    a = _firma(tmp_path, NIP_A, "NOWA")
    ust = _ustawienia(tmp_path)
    assert configi_do_zadan(ust) == (a.config,)
    b = _firma(tmp_path, NIP_B, "NOWA")
    assert configi_do_zadan(ust) == (a.config, b.config)


def test_firma_stara_i_zagubiona_nie_trafia_do_configi_zadan(tmp_path: Path) -> None:
    a = _firma(tmp_path, NIP_A, "NOWA")
    _firma(tmp_path, NIP_B, "STARA")
    _firma(tmp_path, NIP_C, "ZAGUBIONA")
    assert configi_do_zadan(_ustawienia(tmp_path)) == (a.config,)


def test_zadanie_zlecone_dla_a_konczy_sie_w_a(tmp_path: Path) -> None:
    # Config bierze się z sesji w chwili zlecenia. Po przejściu na B zlecenie wcześniejsze zostaje przy A.
    a = _firma(tmp_path, NIP_A, "NOWA")
    b = _firma(tmp_path, NIP_B, "NOWA")
    klient = _klient(_aplikacja(tmp_path))

    odpowiedz = klient.post(f"/firmy/{NIP_A}/otworz", data={"csrf": _token_firmy(klient)})
    assert odpowiedz.status_code == 303
    zlecone_dla_a = klient.get("/op/test/config").json()["config"]
    assert zlecone_dla_a == str(a.config)

    odpowiedz = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": _token_firmy(klient)})
    assert odpowiedz.status_code == 303
    assert klient.get("/op/test/config").json()["config"] == str(b.config)
    assert zlecone_dla_a == str(a.config)


def test_id_spoza_rejestru_daje_409(tmp_path: Path) -> None:
    _firma(tmp_path, NIP_A, "NOWA")
    klient = _klient(_aplikacja(tmp_path))
    odpowiedz = klient.post("/firmy/9999999999/otworz", data={"csrf": _token_firmy(klient)})
    assert odpowiedz.status_code == 409
    assert "nie jest w rejestrze firm" in odpowiedz.text


@pytest.mark.parametrize(
    ("stan", "kopia", "inna"),
    [
        ("NOWA", None, None),
        ("ZAGUBIONA", None, "awaria"),
        ("BRAK", None, "awaria"),
        ("STARA", "nowe-ksiegi", "nowe-ksiegi"),
    ],
)
def test_kopia_sprawdz_plik_przechodzi_bez_bazy_a_inna_operacja_przekierowuje(
    tmp_path: Path, stan: str, kopia: str | None, inna: str | None
) -> None:
    _firma(tmp_path, NIP_A, stan)
    klient = _klient(_aplikacja(tmp_path), NIP_A)
    for sciezka, oczekiwane in (("/op/rdzen/kopia_sprawdz_plik", kopia), ("/op/rdzen/inna", inna)):
        odpowiedz = klient.post(sciezka, data={"csrf": CSRF})
        if oczekiwane is None:
            assert odpowiedz.status_code == 200, sciezka
        else:
            assert odpowiedz.status_code == 303, sciezka
            assert odpowiedz.headers["location"] == f"/firmy/{NIP_A}/{oczekiwane}"


def test_lista_firm_nie_otwiera_bazy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _firma(tmp_path, NIP_A, "NOWA")
    # Uszkodzony plik bazy: kontrola spójności (quick_check) by go wykryła, lista firm nie może go otwierać
    (tmp_path / NIP_A / NAZWA_NOWEJ_BAZY).write_bytes(b"uszkodzona-baza")
    klient = _klient(_aplikacja(tmp_path))

    def zakaz(*_args: object, **_kwargs: object) -> sqlite3.Connection:
        raise AssertionError("lista firm otworzyła bazę")

    monkeypatch.setattr(sqlite3, "connect", zakaz)
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    assert "Księgi w nowym programie." in odpowiedz.text
