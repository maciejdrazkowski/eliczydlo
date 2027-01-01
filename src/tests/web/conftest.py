"""Fikstury testów strony.

Piaskownica jak w diagnostyce programu (wzorzec 1): podmiot zakładany
PRODUKCYJNĄ procedurą `uslugi.inicjacja.zaloz_podmiot` w `tmp_path`, z
własnym rejestrem pod `tmp_path` (autouse z głównego conftest), z
dopisaną sekcją `[web]`. Prawdziwej bazy (`dane/eliczydlo.db`) żaden
test strony nie dotyka.

Sieć: `_zablokuj_gniazda` (autouse) odcina w KAŻDYM teście strony
połączenia gniazd poza AF_UNIX — operacja sieciowa wykonana w procesie
strony zamiast w workerze czerwieni test. Wyjątek
to wyłącznie `socket.socketpair` pętli zdarzeń (na Windows łączy się po
127.0.0.1), z której korzysta TestClient.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher

from eliczydlo.core import config as core_config
from eliczydlo.konta import magazyn
from eliczydlo.uslugi import inicjacja
from eliczydlo.web.auth import haslo as auth_haslo
from eliczydlo.web.ustawienia import UstawieniaWeb, ustawienia_kont
from tests.stare_fikstury import (
    NIP_TESTOWY,
    kontekst_testowy,
    uzupelnij_braki_konfiguracji,
    wskaz_osobe_odpowiedzialna,
)
from tests.web.pomocnicze import (
    ADRES,
    KLUCZ_SESJI,
    KLUCZ_TOTP,
    SEKCJA_WEB,
    SiecZablokowanaWebError,
    Konto,
    Zegar,
    zaloz_konto,
)


@pytest.fixture(autouse=True)
def _zablokuj_gniazda(monkeypatch: pytest.MonkeyPatch) -> None:
    lokalnie = threading.local()
    af_unix = getattr(socket, "AF_UNIX", None)
    oryg_connect = socket.socket.connect
    oryg_connect_ex = socket.socket.connect_ex
    oryg_para = socket.socketpair

    def dozwolone(gniazdo: socket.socket) -> bool:
        return (af_unix is not None and gniazdo.family == af_unix) or getattr(lokalnie, "para", False)

    def odmowa(cel: object) -> SiecZablokowanaWebError:
        return SiecZablokowanaWebError(
            f"SIEĆ W PROCESIE STRONY: próba połączenia z {cel!r}. Operacja sieciowa idzie przez "
            "uslugi.kolejka.zlec do workera, nie w procesie strony."
        )

    def connect(self: socket.socket, adres: Any) -> None:
        if not dozwolone(self):
            raise odmowa(adres)
        oryg_connect(self, adres)

    def connect_ex(self: socket.socket, adres: Any) -> int:
        if not dozwolone(self):
            raise odmowa(adres)
        return oryg_connect_ex(self, adres)

    def para(*args: Any, **kwargs: Any) -> tuple[socket.socket, socket.socket]:
        lokalnie.para = True
        try:
            return oryg_para(*args, **kwargs)
        finally:
            lokalnie.para = False

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        raise odmowa(host)

    def create_connection(adres: Any, *args: Any, **kwargs: Any) -> Any:
        raise odmowa(adres)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "socketpair", para)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", create_connection)


@pytest.fixture(autouse=True)
def _szybki_argon2(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parametry argon2 produkcji kosztują ~19 MiB i dziesiątki ms na skrót;
    testy liczą ich setki. Format skrótu ten sam, więc weryfikacja działa
    identycznie."""
    monkeypatch.setattr(auth_haslo, "HASZER", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
    monkeypatch.setattr(auth_haslo, "_ATRAPA", None)


@pytest.fixture
def zegar(monkeypatch: pytest.MonkeyPatch) -> Zegar:
    """Zegar strony i wiersza poleceń (`web.ustawienia.teraz_utc`, którego
    używa `eliczydlo web …`): link z CLI i strona liczą czas tak samo."""
    z = Zegar()
    monkeypatch.setattr("eliczydlo.web.ustawienia.teraz_utc", z)
    return z


@pytest.fixture
def forma_prawna() -> str:
    """Forma prawna podmiotu piaskownicy: `jdg` (tor KPiR) albo `sp_zoo`
    (księgi handlowe). Test obu torów podstawia ją parametryzacją:
    `@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])`."""
    return "jdg"


@pytest.fixture
def podmiot_web(tmp_path: Path, _rejestr_podmiotow_pod_tmp: Path, forma_prawna: str) -> Path:
    """Plik config.toml podmiotu piaskownicy z sekcją `[web]`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy(reason="piaskownica strony"),
        nip=NIP_TESTOWY,
        nazwa="PIASKOWNICA STRONY",
        data_rozpoczecia=datetime(2026, 1, 1).date(),
        sekrety_katalog=(tmp_path / "sekrety").as_posix(),
        rejestr=_rejestr_podmiotow_pod_tmp,
        forma_prawna=forma_prawna,
    )
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    if forma_prawna == "sp_zoo":
        wskaz_osobe_odpowiedzialna(wynik.plik_config)
    with wynik.plik_config.open("ab") as plik:
        plik.write(SEKCJA_WEB)
    return wynik.plik_config


@pytest.fixture
def ustawienia(podmiot_web: Path, zegar: Zegar) -> UstawieniaWeb:
    cfg = core_config.wczytaj(sciezka_config=podmiot_web)
    return UstawieniaWeb(
        cfg=cfg,
        konta=ustawienia_kont(cfg),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
        zegar=zegar,
    )


@pytest.fixture
def web_db(ustawienia: UstawieniaWeb) -> Iterator[Any]:
    conn = magazyn.otworz(ustawienia.konta.baza_kont)
    yield conn
    conn.close()


@pytest.fixture
def konto(web_db: Any, zegar: Zegar) -> Konto:
    return zaloz_konto(web_db, zegar)


@pytest.fixture
def baza_ksiegowa(ustawienia: UstawieniaWeb) -> Iterator[Any]:
    """Połączenie z bazą księgową podmiotu piaskownicy do zasiewania danych
    i sprawdzania skutków (produkcyjna ścieżka `otworz_baze`)."""
    from eliczydlo.klienci import sesja as sesja_bazy

    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    yield conn
    conn.close()


@pytest.fixture
def aplikacja(ustawienia: UstawieniaWeb) -> Any:
    from eliczydlo.web.aplikacja import utworz_aplikacje

    return utworz_aplikacje(ustawienia)


@pytest.fixture
def klient(aplikacja: Any) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    with TestClient(
        aplikacja,
        base_url="https://testserver",
        headers={"X-Real-IP": ADRES},
        follow_redirects=False,
    ) as c:
        yield c


@pytest.fixture
def csrf_sesji(klient: Any, konto: Konto, zegar: Zegar) -> str:
    """Pełne logowanie (hasło + TOTP); zwraca token CSRF zalogowanej sesji."""
    from tests.web.pomocnicze import zaloguj

    return zaloguj(klient, zegar)
