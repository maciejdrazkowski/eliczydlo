"""Strona lokalna: bilety, Host, Origin, adres sieciowy i zakończenie procesu.

Serwer dostaje port od systemu (`127.0.0.1:0`), więc żaden test nie zakłada numeru portu.
Czas biletu idzie przez wstrzykiwany zegar, żeby 59 s i 61 s nie trwały naprawdę.
"""

from __future__ import annotations

import dataclasses
import io
import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo import wejscie_cli
from eliczydlo.moduly.rdzen.baza import wstaw_podmiot
from eliczydlo.moduly.rdzen.dane import ZrobKopie
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko, srodowisko_programu
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.przeniesienie import blokada
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.baza.kopia import KATALOG_KOPII, kopie
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import (
    NAZWA_NOWEJ_BAZY,
    NAZWA_ZNACZNIKA,
    StanFirmy,
    sciezka_nowej,
    sciezka_znacznika,
    stan_firmy,
)
from eliczydlo.strona import dziennik
from eliczydlo.strona import lokalna as modul_lokalnej
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme, wczytaj_rejestr
from eliczydlo.strona.dziennik import zamaskuj
from eliczydlo.strona.lokalna import (
    NAGLOWEK_KLUCZA,
    NAZWA_BLOKADY,
    NAZWA_STANU,
    Bilety,
    SesjeLokalne,
    _kopie_dzienne,
    _podlacz_trasy,
    _zajmij_blokade,
    uruchom_lokalna,
    zakoncz_dzialajaca,
)
from eliczydlo.strona.straze import nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

CZAS_CZEKANIA_S = 10.0
KLUCZ_TESTOWY = "klucz-testowy"
NIP = "1122004005"
NIP_DRUGI = "1234563218"
DZIEN_1 = datetime(2027, 1, 1, 9, 0, tzinfo=WARSZAWA)
DZIEN_2 = datetime(2027, 1, 2, 9, 0, tzinfo=WARSZAWA)


def _ustawienia(
    stan: Path, tmp_path: Path, config: Path | None = None, tryb: Tryb = Tryb.LOKALNY
) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=tmp_path / "podmioty.toml",
        config=config,
        origin="",
        stan=stan,
        zegar=Zegar(),
    )


def _czekaj_na_start(wyjscie: io.StringIO) -> dict[str, object]:
    limit = time.monotonic() + CZAS_CZEKANIA_S
    while not wyjscie.getvalue().endswith("\n"):
        assert time.monotonic() < limit, "strona lokalna nie wypisała linii startu"
        time.sleep(0.01)
    dane: object = json.loads(wyjscie.getvalue())
    assert isinstance(dane, dict)
    return dane


def _klucz(stan: Path) -> str:
    dane: object = json.loads((stan / NAZWA_STANU).read_text(encoding="utf-8"))
    assert isinstance(dane, dict)
    klucz = dane["klucz"]
    assert isinstance(klucz, str)
    return klucz


@dataclass
class _Serwer:
    stan: Path
    klucz: str
    adres: str
    wejscie: str
    zapis: BinaryIO
    wyjscie: io.StringIO
    watek: threading.Thread
    wynik: list[int]


def _uruchom(tmp_path: Path, config: Path | None = None, tryb: Tryb = Tryb.LOKALNY) -> _Serwer:
    stan = tmp_path / "stan"
    odczyt, zapis_fd = os.pipe()
    wejscie = os.fdopen(odczyt, "rb")
    zapis = os.fdopen(zapis_fd, "wb")
    wyjscie = io.StringIO()
    wynik: list[int] = []
    watek = threading.Thread(
        target=lambda: wynik.append(
            uruchom_lokalna(_ustawienia(stan, tmp_path, config, tryb), False, wejscie, wyjscie)
        ),
        daemon=True,
    )
    watek.start()
    dane = _czekaj_na_start(wyjscie)
    assert "adres" in dane, wyjscie.getvalue()
    adres = dane["adres"]
    wejscie_startu = dane["wejscie"]
    assert isinstance(adres, str)
    assert isinstance(wejscie_startu, str)
    return _Serwer(
        stan=stan,
        klucz=_klucz(stan),
        adres=adres,
        wejscie=wejscie_startu,
        zapis=zapis,
        wyjscie=wyjscie,
        watek=watek,
        wynik=wynik,
    )


@pytest.fixture
def serwer(tmp_path: Path) -> Iterator[_Serwer]:
    uruchomiony = _uruchom(tmp_path)
    yield uruchomiony
    if not uruchomiony.zapis.closed:
        uruchomiony.zapis.close()
    uruchomiony.watek.join(CZAS_CZEKANIA_S)
    assert not uruchomiony.watek.is_alive()


def _port(serwer: _Serwer) -> int:
    port = urlsplit(serwer.adres).port
    assert port is not None
    return port


def test_port_wybiera_system_i_serwer_na_nim_odpowiada(serwer: _Serwer) -> None:
    assert _port(serwer) > 0
    assert httpx.get(serwer.adres + "/zdrowie").status_code == 200


def test_drugi_raz_ten_sam_bilet_daje_403(serwer: _Serwer) -> None:
    assert httpx.get(serwer.adres + serwer.wejscie).status_code == 200
    assert httpx.get(serwer.adres + serwer.wejscie).status_code == 403


def test_start_oddaje_strone_z_przejsciem_na_glowna_i_bez_referrera(serwer: _Serwer) -> None:
    odpowiedz = httpx.get(serwer.adres + serwer.wejscie)
    assert odpowiedz.status_code == 200
    assert odpowiedz.headers["referrer-policy"] == "no-referrer"
    assert 'content="0; url=/"' in odpowiedz.text


def test_host_zly_example_daje_421(serwer: _Serwer) -> None:
    odpowiedz = httpx.get(serwer.adres + "/zdrowie", headers={"Host": "zly.example"})
    assert odpowiedz.status_code == 421


def test_obcy_origin_przy_post_daje_403(serwer: _Serwer) -> None:
    odpowiedz = httpx.post(
        serwer.adres + "/zakoncz",
        headers={NAGLOWEK_KLUCZA: serwer.klucz, "Origin": "http://obcy.example"},
    )
    assert odpowiedz.status_code == 403
    assert serwer.watek.is_alive()


def test_polaczenie_spoza_petli_zwrotnej_jest_odrzucone(serwer: _Serwer) -> None:
    # Serwer słucha tylko na 127.0.0.1, więc inny adres z pętli zwrotnej działa jak adres sieciowy.
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.2", _port(serwer)), timeout=2)


def test_post_bilet_bez_klucza_daje_403(serwer: _Serwer) -> None:
    assert httpx.post(serwer.adres + "/bilet").status_code == 403


def test_post_zakoncz_z_kluczem_konczy_proces_kodem_0(serwer: _Serwer) -> None:
    odpowiedz = httpx.post(serwer.adres + "/zakoncz", headers={NAGLOWEK_KLUCZA: serwer.klucz})
    assert odpowiedz.status_code == 202
    serwer.watek.join(CZAS_CZEKANIA_S)
    assert serwer.wynik == [0]
    assert not (serwer.stan / NAZWA_STANU).exists()


def test_zamkniecie_wejscia_konczy_proces_kodem_0(serwer: _Serwer) -> None:
    serwer.zapis.close()
    serwer.watek.join(CZAS_CZEKANIA_S)
    assert serwer.wynik == [0]
    assert not (serwer.stan / NAZWA_STANU).exists()


def test_zakonczenie_przy_otwartym_wejsciu_oddaje_kod_0_a_nie_sygnal(tmp_path: Path) -> None:
    # Prawdziwy proces, bo usterka wychodzi dopiero przy zamykaniu interpretera: ramka trzyma wejście otwarte,
    # a wątek, który na nim czeka, nie może zatrzymać wyjścia. Bez kodu ramka nie uruchomi dotychczasowego programu.
    stan_okna = tmp_path / "stan"
    dom = tmp_path / "dom"
    dom.mkdir()
    srodowisko = {
        **os.environ,
        "HOME": str(dom),
        "APPDATA": str(dom),
        "XDG_STATE_HOME": str(stan_okna),
        "LOCALAPPDATA": str(stan_okna),
    }
    with subprocess.Popen(
        [sys.executable, "-m", "eliczydlo.wejscie_cli", "strona-lokalna"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=srodowisko,
        cwd=Path(wejscie_cli.__file__).parents[1],
    ) as proces:
        try:
            assert proces.stdout is not None
            assert proces.stderr is not None
            adres = json.loads(proces.stdout.readline())["adres"]
            [plik_stanu] = stan_okna.glob(f"*/{NAZWA_STANU}")
            odpowiedz = httpx.post(adres + "/zakoncz", headers={NAGLOWEK_KLUCZA: _klucz(plik_stanu.parent)})
            assert odpowiedz.status_code == 202
            assert proces.wait(CZAS_CZEKANIA_S) == 0, proces.stderr.read()
        finally:
            proces.kill()


def test_drugi_start_w_tym_samym_stanie_daje_odmowe(serwer: _Serwer, tmp_path: Path) -> None:
    wyjscie = io.StringIO()
    kod = uruchom_lokalna(_ustawienia(serwer.stan, tmp_path), False, io.BytesIO(), wyjscie)
    assert kod == 1
    assert '"kod":"strona.nie_wstala"' in wyjscie.getvalue()


def test_zakoncz_dzialajaca_konczy_serwer_kodem_0(serwer: _Serwer) -> None:
    assert zakoncz_dzialajaca(serwer.stan, 5.0) == 0
    serwer.watek.join(CZAS_CZEKANIA_S)
    assert serwer.wynik == [0]


def test_zakoncz_bez_dzialajacego_procesu_daje_0(tmp_path: Path) -> None:
    assert zakoncz_dzialajaca(tmp_path / "stan", 1.0) == 0


def test_zakoncz_gdy_proces_nie_konczy_daje_3_po_czasie(tmp_path: Path) -> None:
    stan = tmp_path / "stan"
    stan.mkdir()
    blokada = _zajmij_blokade(stan / NAZWA_BLOKADY)
    assert blokada is not None
    try:
        assert zakoncz_dzialajaca(stan, 0.3) == 3
    finally:
        blokada.close()


def _klient(czas: list[float]) -> tuple[TestClient, Bilety, FastAPI]:
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://testserver",
        stan=None,
        zegar=Zegar(),
    )
    bilety = Bilety(teraz=lambda: czas[0])
    app = FastAPI()
    app.state.sesje = {}
    _podlacz_trasy(app, ust, bilety, SesjeLokalne(app.state.sesje), KLUCZ_TESTOWY, lambda: None)
    return TestClient(app), bilety, app


def test_bilet_po_61_sekundach_jest_odrzucony() -> None:
    czas = [0.0]
    _, bilety, _ = _klient(czas)
    bilet = bilety.wydaj()
    czas[0] = 61.0
    assert bilety.zuzyj(bilet) is False


def test_bilet_po_59_sekundach_jest_przyjety_i_zakłada_sesje() -> None:
    czas = [0.0]
    klient, bilety, app = _klient(czas)
    bilet = bilety.wydaj()
    czas[0] = 59.0
    odpowiedz = klient.get(f"/start?bilet={bilet}")
    assert odpowiedz.status_code == 200
    klucz_sesji = klient.cookies.get(nazwa_ciastka(Tryb.LOKALNY))
    assert klucz_sesji is not None
    assert klucz_sesji in app.state.sesje


def test_post_bilet_z_kluczem_wydaje_nowy_bilet() -> None:
    klient, _, _ = _klient([0.0])
    odpowiedz = klient.post("/bilet", headers={NAGLOWEK_KLUCZA: KLUCZ_TESTOWY})
    assert odpowiedz.status_code == 200
    assert str(odpowiedz.json()["wejscie"]).startswith("/start?bilet=")


def _config_firmy(tmp_path: Path, stan: str, nip: str = NIP) -> Path:
    """config.toml firmy NIP w stanie STARA, ZAGUBIONA albo NOWA. Baza NOWA jest migrowana, bo zadania w tle ją otwierają."""
    dom = tmp_path / nip
    dom.mkdir()
    config = dom / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{nip}"\nnazwa = "Firma {nip}"\n\n[sciezki]\nbaza_danych = "stara.sqlite"\n',
        encoding="utf-8",
    )
    if stan == "STARA":
        (dom / "stara.sqlite").write_bytes(b"stara")
    elif stan == "ZAGUBIONA":
        (dom / NAZWA_ZNACZNIKA).write_text('{"stan": "przelaczono"}', encoding="utf-8")
    elif stan == "NOWA":
        conn = otworz(dom / NAZWA_NOWEJ_BAZY)
        try:
            migruj(conn, teraz=datetime(2027, 1, 10, 12, 0, tzinfo=UTC))
        finally:
            conn.close()
    return config.resolve()


def _firma_w_rejestrze(tmp_path: Path, stan: str) -> None:
    """Firma NIP w rejestrze w stanie STARA, ZAGUBIONA albo NOWA."""
    config = _config_firmy(tmp_path, stan)
    dopisz_firme(tmp_path / "podmioty.toml", WpisFirmy(id=NIP, nazwa=f"Firma {NIP}", config=config))


def _token(klient: httpx.Client) -> str:
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    dopasowanie = re.search(r'name="csrf" value="([^"]+)"', odpowiedz.text)
    assert dopasowanie is not None
    return dopasowanie.group(1)


def _klient_sesji(serwer: _Serwer) -> httpx.Client:
    """Klient z ciasteczkiem sesji, zdobytym tak jak przy otwarciu strony z biletu."""
    klient = httpx.Client(base_url=serwer.adres, follow_redirects=False)
    odpowiedz = klient.get(serwer.wejscie)
    assert odpowiedz.status_code == 200
    return klient


def _zakoncz(serwer: _Serwer) -> None:
    serwer.zapis.close()
    serwer.watek.join(CZAS_CZEKANIA_S)
    assert not serwer.watek.is_alive()


def test_start_wypisuje_jedna_linie_json_i_zapisuje_strona_json(serwer: _Serwer) -> None:
    assert len(serwer.wyjscie.getvalue().splitlines()) == 1
    assert json.loads(serwer.wyjscie.getvalue())["adres"] == serwer.adres
    stan = json.loads((serwer.stan / NAZWA_STANU).read_text(encoding="utf-8"))
    assert stan == {"pid": os.getpid(), "adres": serwer.adres, "klucz": serwer.klucz}


class _ZbierajRekordy(logging.Handler):
    def __init__(self, rekordy: list[logging.LogRecord]) -> None:
        super().__init__(logging.DEBUG)
        self._rekordy = rekordy

    def emit(self, record: logging.LogRecord) -> None:
        self._rekordy.append(record)


_LOGGERY_PROGRAMU = ("", "eliczydlo", "uvicorn", "uvicorn.error", "uvicorn.access")


def test_dziennik_nie_zapisuje_biletu(serwer: _Serwer) -> None:
    bilet = serwer.wejscie.removeprefix("/start?bilet=")
    rekordy: list[logging.LogRecord] = []
    zbieracz = _ZbierajRekordy(rekordy)
    loggery = [logging.getLogger(nazwa) for nazwa in _LOGGERY_PROGRAMU]
    poziomy = [lg.level for lg in loggery]
    for lg in loggery:
        lg.addHandler(zbieracz)
        lg.setLevel(logging.DEBUG)
    try:
        assert httpx.get(serwer.adres + serwer.wejscie).status_code == 200
        assert httpx.get(serwer.adres + "/start?bilet=" + bilet).status_code == 403
        assert httpx.get(serwer.adres + "/zdrowie").status_code == 200
    finally:
        for lg, poziom in zip(loggery, poziomy, strict=True):
            lg.removeHandler(zbieracz)
            lg.setLevel(poziom)
    # Klient httpx działa w tym samym procesie i loguje własny adres, więc jego rekordy pomijam
    programu = [r for r in rekordy if not r.name.startswith(("httpx", "httpcore"))]
    assert not any(r.name == "uvicorn.access" for r in programu)
    assert not any(bilet in logging.Formatter().format(r) for r in programu)


def test_zamaskuj_usuwa_wartosci_biletu_linku_i_csrf() -> None:
    tekst = 'GET /start?bilet=AbC-_1 HTTP/1.1 200, /logowanie/link/TOK_9x, csrf=Z9f'
    wynik = zamaskuj(tekst)
    assert "AbC-_1" not in wynik
    assert "TOK_9x" not in wynik
    assert "Z9f" not in wynik
    assert "bilet=***" in wynik
    assert "/logowanie/link/***" in wynik


def test_rekord_z_adresem_jako_obiektem_tez_jest_maskowany(caplog: pytest.LogCaptureFixture) -> None:
    class _Adres:
        def __str__(self) -> str:
            return "http://127.0.0.1:8000/start?bilet=abc_DEF-123"

    dziennik.zabezpiecz_dziennik()
    with caplog.at_level(logging.INFO, logger="proba.adresu"):
        logging.getLogger("proba.adresu").info("Żądanie: %s %d", _Adres(), 200)

    assert caplog.messages == ["Żądanie: http://127.0.0.1:8000/start?bilet=*** 200"]


def test_start_i_lista_firm_nie_otwieraja_bazy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _firma_w_rejestrze(tmp_path, "NOWA")
    # Zadania w tle czytają configi NOWA; tu je wyłączam, żeby test sprawdzał tylko start i listę
    monkeypatch.setattr(modul_lokalnej, "configi_do_zadan", lambda _ust: ())

    def zakaz(*_args: object, **_kwargs: object) -> sqlite3.Connection:
        raise AssertionError("start albo lista firm otworzyły bazę")

    monkeypatch.setattr(sqlite3, "connect", zakaz)
    serwer = _uruchom(tmp_path)
    try:
        klient = _klient_sesji(serwer)
        odpowiedz = klient.get("/firmy")
        assert odpowiedz.status_code == 200
        assert "Księgi w nowym programie." in odpowiedz.text
        klient.close()
    finally:
        _zakoncz(serwer)


@pytest.mark.parametrize(("stan", "ekran"), [("STARA", "nowe-ksiegi"), ("ZAGUBIONA", "awaria")])
def test_firma_stara_i_zagubiona_dostaje_wlasciwy_ekran(tmp_path: Path, stan: str, ekran: str) -> None:
    _firma_w_rejestrze(tmp_path, stan)
    serwer = _uruchom(tmp_path)
    try:
        klient = _klient_sesji(serwer)
        odpowiedz = klient.post(f"/firmy/{NIP}/otworz", data={"csrf": _token(klient)})
        assert odpowiedz.status_code == 303
        assert odpowiedz.headers["location"] == f"/firmy/{NIP}/{ekran}"
        klient.close()
    finally:
        _zakoncz(serwer)


def test_start_z_nowe_ksiegi_idzie_na_ekran_ksiag_firmy(tmp_path: Path) -> None:
    # Ramka po przełączeniu otwiera stronę z --nowe-ksiegi. Wynik stoi na ekranie Nowe księgi, więc start tam idzie,
    # także gdy firma jest już w nowych księgach i jej przekierowanie nie ma dokąd prowadzić.
    ust = _ustawienia(tmp_path / "stan", tmp_path)
    wpis = WpisFirmy(id=NIP, nazwa="Firma Testowa", config=tmp_path / "config.toml")
    firma = modul_lokalnej.FirmaStartowa(wpis=wpis, powod="")

    assert modul_lokalnej._adres_po_starcie(ust, firma, True) == f"/firmy/{NIP}/nowe-ksiegi"


def test_zamkniecie_wejscia_w_trakcie_zadania_zapisuje_wynik_i_konczy_kodem_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    zaczeto = threading.Event()
    wynik = tmp_path / "wynik-zadania.txt"

    def zadanie(_configi: object, stop: threading.Event, _sr: object) -> None:
        zaczeto.set()
        # Zadanie trwa, dopóki serwer nie poprosi o koniec; wtedy zapisuje wynik i kończy się
        stop.wait(CZAS_CZEKANIA_S)
        wynik.write_text("wykonane", encoding="utf-8")

    monkeypatch.setattr(modul_lokalnej, "wykonuj_zadania", zadanie)
    serwer = _uruchom(tmp_path)
    try:
        assert zaczeto.wait(CZAS_CZEKANIA_S)
        serwer.zapis.close()
        serwer.watek.join(CZAS_CZEKANIA_S)
        assert not serwer.watek.is_alive()
        assert serwer.wynik == [0]
        assert wynik.read_text(encoding="utf-8") == "wykonane"
    finally:
        if not serwer.zapis.closed:
            serwer.zapis.close()


def test_polecenie_strona_lokalna_przekazuje_opcje_do_strony(monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania: list[list[str]] = []

    def strona(argv: list[str]) -> int:
        wywolania.append(argv)
        return 7

    monkeypatch.setattr(modul_lokalnej, "main", strona)
    assert wejscie_cli.main(["strona-lokalna", "--config", "config.toml", "--czekaj", "0"]) == 7
    assert wywolania == [["--config", "config.toml", "--czekaj", "0"]]


def test_bez_firmy_serwer_wstaje_i_pokazuje_liste(serwer: _Serwer) -> None:
    klient = _klient_sesji(serwer)
    odpowiedz = klient.get("/firmy")
    assert odpowiedz.status_code == 200
    klient.close()


def test_nieznany_powod_na_liscie_nie_pokazuje_komunikatu(serwer: _Serwer) -> None:
    klient = _klient_sesji(serwer)
    odpowiedz = klient.get("/firmy?powod=cos-innego")
    assert odpowiedz.status_code == 200
    assert "nie da się odczytać jako config firmy" not in odpowiedz.text
    klient.close()


def _start_z_biletem(serwer: _Serwer) -> tuple[httpx.Client, str]:
    """Klient z ciasteczkiem sesji i treść strony startu, która przekierowuje dalej."""
    klient = httpx.Client(base_url=serwer.adres, follow_redirects=False)
    odpowiedz = klient.get(serwer.wejscie)
    assert odpowiedz.status_code == 200
    return klient, odpowiedz.text


def test_config_przy_pustym_rejestrze_dopisuje_firme_i_otwiera_ja(tmp_path: Path) -> None:
    config = _config_firmy(tmp_path, "NOWA")
    serwer = _uruchom(tmp_path, config)
    try:
        klient, strona = _start_z_biletem(serwer)
        assert 'content="0; url=/"' in strona
        # Sesja ma firmę, więc `/` nie odsyła na listę firm
        assert klient.get("/").headers["location"] != "/firmy"
        wpisy = wczytaj_rejestr(tmp_path / "podmioty.toml")
        assert [(w.id, w.config) for w in wpisy] == [(NIP, config)]
        klient.close()
    finally:
        _zakoncz(serwer)


def test_drugi_start_z_tym_samym_configiem_nie_dopisuje_ponownie(tmp_path: Path) -> None:
    config = _config_firmy(tmp_path, "NOWA")
    pierwszy = _uruchom(tmp_path, config)
    _zakoncz(pierwszy)
    drugi = _uruchom(tmp_path, config)
    try:
        klient, strona = _start_z_biletem(drugi)
        assert 'content="0; url=/"' in strona
        klient.close()
    finally:
        _zakoncz(drugi)
    assert [w.config for w in wczytaj_rejestr(tmp_path / "podmioty.toml")] == [config]


def test_config_firmy_z_rejestru_wchodzi_bez_dopisywania(tmp_path: Path) -> None:
    _firma_w_rejestrze(tmp_path, "STARA")
    config = (tmp_path / NIP / "config.toml").resolve()
    serwer = _uruchom(tmp_path, config)
    try:
        klient, strona = _start_z_biletem(serwer)
        assert f'content="0; url=/firmy/{NIP}/nowe-ksiegi"' in strona
        klient.close()
    finally:
        _zakoncz(serwer)
    assert [w.config for w in wczytaj_rejestr(tmp_path / "podmioty.toml")] == [config]


def test_config_firmy_zagubionej_pokazuje_ekran_zniknietego_pliku(tmp_path: Path) -> None:
    config = _config_firmy(tmp_path, "ZAGUBIONA")
    serwer = _uruchom(tmp_path, config)
    try:
        klient, strona = _start_z_biletem(serwer)
        assert f'content="0; url=/firmy/{NIP}/awaria"' in strona
        ekran = klient.get(f"/firmy/{NIP}/awaria")
        assert "zniknął" in ekran.text
        klient.close()
    finally:
        _zakoncz(serwer)


def test_nieczytelny_config_pokazuje_liste_z_komunikatem(tmp_path: Path) -> None:
    config = tmp_path / "zepsuty" / "config.toml"
    config.parent.mkdir()
    config.write_text("[firma\nnip =", encoding="utf-8")
    serwer = _uruchom(tmp_path, config)
    try:
        klient, strona = _start_z_biletem(serwer)
        assert 'content="0; url=/firmy?powod=config_nieczytelny"' in strona
        lista = klient.get("/firmy?powod=config_nieczytelny")
        assert lista.status_code == 200
        assert "nie da się odczytać jako config firmy" in lista.text
        klient.close()
    finally:
        _zakoncz(serwer)
    assert wczytaj_rejestr(tmp_path / "podmioty.toml") == ()


def test_ten_sam_nip_pod_innym_configiem_to_komunikat(tmp_path: Path) -> None:
    config_a = _config_firmy(tmp_path, "NOWA")
    pierwszy = _uruchom(tmp_path, config_a)
    _zakoncz(pierwszy)
    inny = tmp_path / "inny" / "config.toml"
    inny.parent.mkdir()
    inny.write_text(f'[firma]\nnip = "{NIP}"\nnazwa = "Ta sama firma"\n', encoding="utf-8")
    drugi = _uruchom(tmp_path, inny)
    try:
        klient, strona = _start_z_biletem(drugi)
        assert 'content="0; url=/firmy?powod=nip_w_innym_configu"' in strona
        lista = klient.get("/firmy?powod=nip_w_innym_configu")
        assert "z innym configiem" in lista.text
        klient.close()
    finally:
        _zakoncz(drugi)
    assert [w.config for w in wczytaj_rejestr(tmp_path / "podmioty.toml")] == [config_a]


def test_start_z_configiem_uzupelnia_brakujacy_znacznik(tmp_path: Path) -> None:
    config = _config_firmy(tmp_path, "NOWA")
    serwer = _uruchom(tmp_path, config)
    _zakoncz(serwer)

    stara = tmp_path / NIP / "stara.sqlite"
    assert json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))["stan"] == "przelaczono"
    # Bez znacznika zniknięcie nowego pliku dałoby STARA; ze znacznikiem firma jest zagubiona.
    sciezka_nowej(stara).unlink()
    assert stan_firmy(stara) is StanFirmy.ZAGUBIONA


def test_kopia_nie_uzupelnia_znacznika(tmp_path: Path) -> None:
    _firma_w_rejestrze(tmp_path, "NOWA")
    config = (tmp_path / NIP / "config.toml").resolve()
    serwer = _uruchom(tmp_path, config, Tryb.KOPIA)
    _zakoncz(serwer)

    assert not sciezka_znacznika(tmp_path / NIP / "stara.sqlite").exists()


def test_blad_zapisu_znacznika_przy_starcie_nie_przerywa_startu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    config = _config_firmy(tmp_path, "NOWA")

    def zepsuty(_stara: Path) -> None:
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(blokada, "uzupelnij_znacznik", zepsuty)

    with caplog.at_level(logging.WARNING):
        serwer = _uruchom(tmp_path, config)
    try:
        klient, strona = _start_z_biletem(serwer)
        assert 'content="0; url=/"' in strona
        klient.close()
    finally:
        _zakoncz(serwer)
    assert "brak miejsca na dysku" in caplog.text


def _zaloz_podmiot(baza: Path, nip: str) -> None:
    """Wpisuje podmiot i nazwę firmy w bazie, jak `_utworz_baze`. Bez nich `wczytaj_firme` daje `firma.brak`."""
    teraz = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
    od = date(2027, 1, 1)
    conn = otworz(baza)
    try:
        with transakcja(conn):
            wstaw_podmiot(conn, nip, od, teraz)
            zmien_od(conn, "ustawienie", od, {"wartosc": f"Firma {nip}"}, {"klucz": "firma.nazwa"}, teraz=teraz)
    finally:
        conn.close()


def _jedna_nowa_firma(tmp_path: Path) -> Path:
    """Firma NIP w rejestrze w stanie NOWA, z podmiotem i nazwą. Zwraca config."""
    _firma_w_rejestrze(tmp_path, "NOWA")
    _zaloz_podmiot(tmp_path / NIP / NAZWA_NOWEJ_BAZY, NIP)
    return (tmp_path / NIP / "config.toml").resolve()


def _dwie_nowe_firmy(tmp_path: Path) -> tuple[Path, Path]:
    """Dwie firmy NOWA w rejestrze, w kolejności dopisania. Zwraca ich configi."""
    config_a = _jedna_nowa_firma(tmp_path)
    config_b = _config_firmy(tmp_path, "NOWA", NIP_DRUGI)
    _zaloz_podmiot(config_b.parent / NAZWA_NOWEJ_BAZY, NIP_DRUGI)
    dopisz_firme(tmp_path / "podmioty.toml", WpisFirmy(id=NIP_DRUGI, nazwa=f"Firma {NIP_DRUGI}", config=config_b))
    return config_a, config_b


def _ust_kopii(tmp_path: Path) -> UstawieniaStrony:
    return _ustawienia(tmp_path / "stan", tmp_path)


def _srodowisko(dzien: datetime) -> Srodowisko:
    # Zegar stały, żeby dzienna kopia nie zależała od godziny, o której biegną testy.
    return dataclasses.replace(srodowisko_programu(), zegar=Zegar(staly=dzien))


def _kopie_firmy(config: Path) -> tuple[str, ...]:
    return tuple(kopia.nazwa for kopia in kopie(config.parent / KATALOG_KOPII))


def _stany_kopii(config: Path) -> list[str]:
    # Stany wierszy `rdzen.kopia_zrob` w bazie firmy, czytane tylko do odczytu.
    conn = sqlite3.connect(config.parent / NAZWA_NOWEJ_BAZY)
    try:
        wiersze = conn.execute("SELECT stan FROM wykonanie_operacji WHERE operacja = 'rdzen.kopia_zrob'").fetchall()
    finally:
        conn.close()
    return [stan for (stan,) in wiersze]


def test_pierwszy_start_tworzy_jedna_kopie_i_wpis_udany(tmp_path: Path) -> None:
    config = _jedna_nowa_firma(tmp_path)

    _kopie_dzienne(_ust_kopii(tmp_path), threading.Event(), _srodowisko(DZIEN_1))

    assert len(_kopie_firmy(config)) == 1
    assert _stany_kopii(config) == ["wykonane"]


def test_drugi_start_tego_samego_dnia_nie_tworzy_drugiego_pliku(tmp_path: Path) -> None:
    config = _jedna_nowa_firma(tmp_path)
    ust = _ust_kopii(tmp_path)
    _kopie_dzienne(ust, threading.Event(), _srodowisko(DZIEN_1))

    _kopie_dzienne(ust, threading.Event(), _srodowisko(DZIEN_1))

    assert len(_kopie_firmy(config)) == 1


def test_kopia_zrobiona_recznie_wczesniej_tego_dnia_blokuje_start(tmp_path: Path) -> None:
    config = _jedna_nowa_firma(tmp_path)
    sr = _srodowisko(DZIEN_1)
    # Wiersz poleceń zleca kopię bez `raz_dziennie`, więc ta kopia powstaje zawsze i liczy się jako dzisiejsza.
    wynik = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=Wykonawca(osoba="Anna Testowa", wejscie=Wejscie.CLI),
            op=sr.rejestr.operacja("rdzen.kopia_zrob"),
            dane=ZrobKopie(),
            id_polecenia=sr.nowe_id(),
        ),
    )
    assert wynik.stan is StanWykonania.WYKONANE
    assert len(_kopie_firmy(config)) == 1

    _kopie_dzienne(_ust_kopii(tmp_path), threading.Event(), sr)

    assert len(_kopie_firmy(config)) == 1


def test_nastepnego_dnia_wedlug_zegara_powstaje_nowa_kopia(tmp_path: Path) -> None:
    config = _jedna_nowa_firma(tmp_path)
    ust = _ust_kopii(tmp_path)
    _kopie_dzienne(ust, threading.Event(), _srodowisko(DZIEN_1))

    _kopie_dzienne(ust, threading.Event(), _srodowisko(DZIEN_2))

    assert len(_kopie_firmy(config)) == 2


def test_tryb_kopia_nie_zleca_kopii_dziennej(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zlecone: list[object] = []
    monkeypatch.setattr(modul_lokalnej, "wykonaj", lambda _sr, zlecenie: zlecone.append(zlecenie))
    config = _jedna_nowa_firma(tmp_path)

    serwer = _uruchom(tmp_path, config, Tryb.KOPIA)
    _zakoncz(serwer)

    assert zlecone == []
    assert _kopie_firmy(config) == ()


def test_odmowa_jednej_firmy_idzie_do_logu_a_druga_dostaje_kopie(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config_a, config_b = _dwie_nowe_firmy(tmp_path)
    # Katalog kopii, który jest plikiem, nie pozwala zrobić kopii, więc operacja odmawia bez wyjątku.
    (config_a.parent / KATALOG_KOPII).write_text("to nie katalog", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        _kopie_dzienne(_ust_kopii(tmp_path), threading.Event(), _srodowisko(DZIEN_1))

    assert len(_kopie_firmy(config_b)) == 1
    assert str(config_a) in caplog.text
    assert "kopia powstanie przy następnym starcie" in caplog.text


def test_wyjatek_jednej_firmy_idzie_do_logu_a_druga_dostaje_kopie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    config_a, config_b = _dwie_nowe_firmy(tmp_path)
    prawdziwa = modul_lokalnej.wykonaj

    def z_wyjatkiem(sr: Srodowisko, zlecenie: Any) -> Any:
        if zlecenie.config == config_a:
            raise RuntimeError("wybuch w pierwszej firmie")
        return prawdziwa(sr, zlecenie)

    monkeypatch.setattr(modul_lokalnej, "wykonaj", z_wyjatkiem)

    with caplog.at_level(logging.WARNING):
        _kopie_dzienne(_ust_kopii(tmp_path), threading.Event(), _srodowisko(DZIEN_1))

    assert _kopie_firmy(config_a) == ()
    assert len(_kopie_firmy(config_b)) == 1
    assert str(config_a) in caplog.text
    assert "wybuch w pierwszej firmie" in caplog.text
    assert "kopia powstanie przy następnym starcie" in caplog.text


def test_stop_przed_nastepna_firma_nie_zaczyna_kopii(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_a, config_b = _dwie_nowe_firmy(tmp_path)
    stop = threading.Event()
    prawdziwa = modul_lokalnej.wykonaj

    def po_pierwszej(sr: Srodowisko, zlecenie: Any) -> Any:
        wynik = prawdziwa(sr, zlecenie)
        stop.set()
        return wynik

    monkeypatch.setattr(modul_lokalnej, "wykonaj", po_pierwszej)

    _kopie_dzienne(_ust_kopii(tmp_path), stop, _srodowisko(DZIEN_1))

    assert len(_kopie_firmy(config_a)) + len(_kopie_firmy(config_b)) == 1


def test_start_nie_czeka_na_kopie_a_zamkniecie_czeka_na_jej_koniec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _jedna_nowa_firma(tmp_path)
    zaczeta = threading.Event()
    zatrzymana = threading.Event()
    puszczona = threading.Event()
    zakonczona = threading.Event()

    def kopia_blokowana(_ust: UstawieniaStrony, stop: threading.Event, _sr: Srodowisko) -> None:
        zaczeta.set()
        stop.wait(CZAS_CZEKANIA_S)
        zatrzymana.set()
        # Kopia trwa dalej po ustawieniu stop, a wyjście ma na nią poczekać.
        puszczona.wait(CZAS_CZEKANIA_S)
        zakonczona.set()

    monkeypatch.setattr(modul_lokalnej, "_kopie_dzienne", kopia_blokowana)

    serwer = _uruchom(tmp_path, config)
    try:
        # Start już wypisał linię, a kopia jeszcze nie skończyła się, bo czeka na stop.
        assert zaczeta.wait(CZAS_CZEKANIA_S)
        assert not zatrzymana.is_set()
        serwer.zapis.close()
        assert zatrzymana.wait(CZAS_CZEKANIA_S)
        assert not zakonczona.is_set()
        # Wątek serwera ma czekać na kopię, więc po krótkim czekaniu nadal działa.
        serwer.watek.join(0.5)
        assert serwer.watek.is_alive()
    finally:
        puszczona.set()
    serwer.watek.join(CZAS_CZEKANIA_S)

    assert not serwer.watek.is_alive()
    assert zakonczona.is_set()
