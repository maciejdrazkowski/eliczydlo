"""Szkielet strony: straże sesji, CSRF i Host, CSP na każdej odpowiedzi, odmowy i pliki w kole.

Dane są fikcyjne. Sesja w testach to wpis w `app.state.sesje`, który w programie wpisuje logowanie.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import tomllib
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, sciezka_nowej, sciezka_starej
from eliczydlo.strona import aplikacja
from eliczydlo.strona.aplikacja import CSP, LIMIT_ZADANIA, utworz
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.kontekst import baza_testowa

ADRES = "http://127.0.0.1:43127"
CIASTKO = "eliczydlo_lokalna"
KLUCZ_SESJI = "klucz-sesji-testowej"
CSRF = "csrf-testowy"
NIP = "1122004005"
PAKIET = Path(aplikacja.__file__).parent
PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"
HTMX_SHA256 = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"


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
    # Pusty rejestr wystarcza: fabryka czyta z niego rejestr i ekrany, a trasy tych testów nie wołają operacji
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=ZoneInfo("Europe/Warsaw"))),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=tmp_path,
        baza=lambda config: sciezka_nowej(sciezka_starej(config)),
    )


@pytest.fixture
def aplikacja_testowa(tmp_path: Path) -> FastAPI:
    app = utworz(_ustawienia(tmp_path), _srodowisko(tmp_path), ekrany=())

    @app.get("/probe")
    def probe() -> dict[str, str]:
        return {"ok": "tak"}

    @app.post("/probe")
    def zapis() -> dict[str, str]:
        return {"zapisano": "tak"}

    @app.get("/odmowa")
    def odmowa() -> None:
        raise Odmowa(kod="firma.brak", komunikat="Firmy nie ma w rejestrze.", co_dalej="Dodaj firmę w rejestrze.")

    @app.get("/blad")
    def blad() -> None:
        raise RuntimeError("sekret-zawartosc-wyjatku")

    return app


@pytest.fixture
def klient(aplikacja_testowa: FastAPI) -> Iterator[TestClient]:
    with TestClient(aplikacja_testowa, base_url=ADRES, follow_redirects=False) as k:
        yield k


@pytest.fixture
def zalogowany(aplikacja_testowa: FastAPI) -> Iterator[TestClient]:
    sesje = cast("dict[str, Tozsamosc]", aplikacja_testowa.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id="1122003017", csrf=CSRF)
    with TestClient(aplikacja_testowa, base_url=ADRES, follow_redirects=False) as k:
        k.cookies.set(CIASTKO, KLUCZ_SESJI, domain="127.0.0.1")
        yield k


def test_zwykle_zadanie_bez_sesji_idzie_na_logowanie(klient: TestClient) -> None:
    odp = klient.get("/probe")
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"


def test_zadanie_htmx_bez_sesji_dostaje_401_z_komunikatem(klient: TestClient) -> None:
    odp = klient.get("/probe", headers={"HX-Request": "true"})
    assert odp.status_code == 401
    assert "Sesja wygasła. Nic nie zapisano." in odp.text
    assert "Zaloguj się w nowej karcie i wyślij formularz jeszcze raz." in odp.text


def test_csp_jest_na_kazdej_odpowiedzi(klient: TestClient, zalogowany: TestClient) -> None:
    odpowiedzi = [
        klient.get("/zdrowie"),
        klient.get("/probe"),
        klient.get("/probe", headers={"HX-Request": "true"}),
        klient.get("/nie-ma-takiej-trasy"),
        klient.get("/statyczne/htmx.min.js"),
        klient.post(
            "/probe",
            content=b"x" * (LIMIT_ZADANIA + 1),
            headers={"Content-Type": "application/octet-stream"},
        ),
        zalogowany.get("/blad"),
        zalogowany.get("/odmowa"),
        zalogowany.post("/sesja/aktywna", data={"csrf": CSRF}),
    ]
    for odp in odpowiedzi:
        assert odp.headers["content-security-policy"] == CSP, odp.url


def test_zdrowie_zwraca_ok_bez_sesji(klient: TestClient) -> None:
    odp = klient.get("/zdrowie")
    assert odp.status_code == 200
    assert odp.text == "ok"


def test_odmowa_pokazuje_komunikat_i_co_dalej(zalogowany: TestClient) -> None:
    odp = zalogowany.get("/odmowa")
    assert odp.status_code == 409
    assert "Firmy nie ma w rejestrze." in odp.text
    assert "Dodaj firmę w rejestrze." in odp.text
    assert "Dodaj firmę w rejestrze." in odp.text


def test_blad_programu_nie_pokazuje_tresci_wyjatku(zalogowany: TestClient) -> None:
    odp = zalogowany.get("/blad")
    assert odp.status_code == 500
    assert "Błąd programu." in odp.text
    assert "sekret-zawartosc-wyjatku" not in odp.text


def test_zapis_bez_csrf_daje_403(zalogowany: TestClient) -> None:
    odp = zalogowany.post("/probe", data={})
    assert odp.status_code == 403
    assert "Formularz jest z poprzedniej sesji. Nic nie zapisano." in odp.text


def test_zapis_z_zlym_csrf_daje_403(zalogowany: TestClient) -> None:
    odp = zalogowany.post("/probe", data={"csrf": "zly-token"})
    assert odp.status_code == 403


def test_zapis_z_poprawnym_csrf_przechodzi(zalogowany: TestClient) -> None:
    odp = zalogowany.post("/probe", data={"csrf": CSRF})
    assert odp.status_code == 200
    assert odp.json() == {"zapisano": "tak"}


@pytest.mark.parametrize("tryb", [Tryb.LOKALNY, Tryb.KOPIA])
def test_sesja_aktywna_przechodzi_lokalnie_i_w_kopii(tmp_path: Path, tryb: Tryb) -> None:
    app = utworz(replace(_ustawienia(tmp_path), tryb=tryb), _srodowisko(tmp_path), ekrany=())
    sesje = cast("dict[str, Tozsamosc]", app.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id="", csrf=CSRF)
    with TestClient(app, base_url=ADRES, follow_redirects=False) as klient:
        klient.cookies.set(nazwa_ciastka(tryb), KLUCZ_SESJI, domain="127.0.0.1")
        odp = klient.post("/sesja/aktywna", data={"csrf": CSRF})
        assert odp.status_code == 204
        assert odp.content == b""
        # Brak tokenu i zły token to ta sama odmowa co przy każdym zapisie
        assert klient.post("/sesja/aktywna", data={}).status_code == 403
        assert klient.post("/sesja/aktywna", data={"csrf": "zly-token"}).status_code == 403
    # Bez ciasteczka sesji zwykłe żądanie idzie na logowanie, a HTMX dostaje 401
    bez_sesji = TestClient(app, base_url=ADRES, follow_redirects=False)
    odp = bez_sesji.post("/sesja/aktywna", data={"csrf": CSRF})
    assert odp.status_code == 303
    assert odp.headers["location"] == "/logowanie"
    odp = bez_sesji.post("/sesja/aktywna", data={"csrf": CSRF}, headers={"HX-Request": "true"})
    assert odp.status_code == 401


def test_obcy_origin_daje_403_zanim_sprawdzi_sesje(klient: TestClient) -> None:
    odp = klient.post("/probe", headers={"Origin": "http://obcy.example"})
    assert odp.status_code == 403


def test_obcy_origin_przy_zapisie_w_sesji_daje_403(zalogowany: TestClient) -> None:
    obcy = zalogowany.post("/probe", data={"csrf": CSRF}, headers={"Origin": "http://obcy.example"})
    wlasny = zalogowany.post("/probe", data={"csrf": CSRF}, headers={"Origin": ADRES})
    assert obcy.status_code == 403
    assert wlasny.status_code == 200


def test_utworz_serwerowa_czyta_ustawienia_ze_srodowiska(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rejestr = tmp_path / "rejestr.toml"
    config = tmp_path / "config.toml"
    config.write_text(
        '[strona]\norigin = "https://ksiegi.example"\nbaza_kont = "konta.db"\nrp_id = "ksiegi.example"\n',
        encoding="utf-8",
    )
    # Logowanie serwera czyta klucze z poświadczeń systemu, więc testowe klucze leżą w katalogu tymczasowym
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir()
    (poswiadczenia / "totp_klucz").write_text("ab" * 32, encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text("cd" * 32, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    monkeypatch.setenv("ELICZYDLO_REJESTR", str(rejestr))
    monkeypatch.setenv("ELICZYDLO_CONFIG", str(config))
    # Firma z sesji ma zmigrowaną bazę, więc straż ją przepuszcza i na serwerze odpowiada trasa lokalna, czyli 404
    dom = tmp_path / "firmy" / NIP
    dom.mkdir(parents=True)
    config_firmy = dom / "config.toml"
    config_firmy.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    baza_testowa(dom / NAZWA_NOWEJ_BAZY).close()
    dopisz_firme(rejestr, WpisFirmy(id=NIP, nazwa=f"Firma {NIP}", config=config_firmy.resolve()))

    app = aplikacja.utworz_serwerowa()

    ust = cast("UstawieniaStrony", app.state.ustawienia)
    assert ust.tryb is Tryb.SERWER
    assert ust.origin == "https://ksiegi.example"
    assert ust.rejestr == rejestr
    # Magazyn sesji serwera czyta bazę kont (tylko do odczytu), więc sesja testowa to wpis w zwykłym słowniku
    app.state.sesje = {"klucz-serwera": Tozsamosc(osoba="Anna Testowa", firma_id=NIP, csrf=CSRF)}
    with TestClient(app, base_url="https://ksiegi.example", follow_redirects=False) as klient:
        klient.cookies.set(nazwa_ciastka(Tryb.SERWER), "klucz-serwera", domain="ksiegi.example")
        # Lista firm działa na serwerze, a otwieranie pliku na tym komputerze tu nie istnieje
        assert klient.get("/firmy").status_code == 200
        assert klient.post("/pliki/abc/otworz", data={"csrf": CSRF}).status_code == 404


def test_obcy_host_daje_421_zanim_trasa_cokolwiek_zrobi(zalogowany: TestClient) -> None:
    odp = zalogowany.post("/probe", data={"csrf": CSRF}, headers={"Host": "obcy.example"})
    assert odp.status_code == 421
    assert "Adres w przeglądarce nie jest adresem tego programu." in odp.text


def test_za_duze_zadanie_daje_413_z_komunikatem(klient: TestClient) -> None:
    odp = klient.post(
        "/probe",
        content=b"x" * (LIMIT_ZADANIA + 1),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert odp.status_code == 413
    assert "Wysłane dane są za duże. Nic nie zapisano." in odp.text
    assert odp.headers["content-security-policy"].startswith("default-src 'self'")


def _importowane(plik: Path) -> list[str]:
    wynik: list[str] = []
    for wezel in ast.walk(ast.parse(plik.read_text(encoding="utf-8"))):
        if isinstance(wezel, ast.Import):
            wynik.extend(alias.name for alias in wezel.names)
        elif isinstance(wezel, ast.ImportFrom) and wezel.level == 0 and wezel.module is not None:
            if wezel.module == "eliczydlo":
                # `from eliczydlo import gui` importuje podpakiet, więc nazwa to eliczydlo.gui
                wynik.extend(f"eliczydlo.{alias.name}" for alias in wezel.names)
            else:
                wynik.append(wezel.module)
    return wynik


def test_strona_nie_importuje_zakazanych_pakietow() -> None:
    zakazane = ("eliczydlo.web", "eliczydlo.gui", "eliczydlo.klienci", "eliczydlo.worker", "eliczydlo.uslugi")
    for plik in PAKIET.rglob("*.py"):
        for modul in _importowane(plik):
            assert not any(modul == z or modul.startswith(z + ".") for z in zakazane), f"{plik.name}: {modul}"


def _pasuje(sciezka: str, wzorzec: str) -> bool:
    # fnmatch nie zna `**/`, więc wzorzec sprawdza się też w wersji bez tego katalogu
    return fnmatch.fnmatchcase(sciezka, wzorzec) or fnmatch.fnmatchcase(sciezka, wzorzec.replace("**/", ""))


def test_kolo_zawiera_szablony_i_statyczne() -> None:
    tekst = PYPROJECT.read_text(encoding="utf-8")
    wzorce: list[str] = tomllib.loads(tekst)["tool"]["setuptools"]["package-data"]["eliczydlo"]
    for katalog in ("szablony", "statyczne"):
        for plik in (PAKIET / katalog).rglob("*"):
            if plik.is_dir():
                continue
            rel = plik.relative_to(PAKIET.parent).as_posix()
            assert any(_pasuje(rel, w) for w in wzorce), f"{rel} nie jest w package-data"


def test_htmx_lokalny_to_wersja_2_0_11_z_pliku() -> None:
    bajty = (PAKIET / "statyczne" / "htmx.min.js").read_bytes()
    assert hashlib.sha256(bajty).hexdigest() == HTMX_SHA256
    assert b'version:"2.0.11"' in bajty
