"""Serwer strony lokalnej: bilety wejścia, sesje z biletu i zakończenie procesu.

Serwer słucha tylko na pętli zwrotnej i na porcie, który wybiera system. Adres i klucz
trafiają do `strona.json`, a jedna linia JSON na standardowe wyjście, żeby ramka nie
musiała zgadywać portu ani czytać go z logu.
"""

from __future__ import annotations

import argparse
import dataclasses
import errno
import functools
import getpass
import hmac
import html
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO, TextIO
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from eliczydlo.moduly.rdzen.dane import ZrobKopie
from eliczydlo.operacje.srodowisko import Srodowisko, srodowisko_programu
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.operacje.zadania import wykonuj_zadania
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme, wczytaj_rejestr
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.dziennik import serwer_uvicorn
from eliczydlo.strona.ekrany import EKRANY, Ekran
from eliczydlo.strona.firmy import (
    POWOD_CONFIG_NIECZYTELNY,
    POWOD_CONFIG_POZA_REJESTREM,
    POWOD_NIP_W_INNYM_CONFIGU,
    _uzupelnij_znacznik,
    configi_do_zadan,
    przekierowanie_firmy,
    srodowisko_strony,
)
from eliczydlo.strona.nowe_ksiegi import podlacz_dotychczasowy
from eliczydlo.strona.nowe_ksiegi_przelaczenie import podlacz_przelaczenie
from eliczydlo.strona.odmowy import strona_odmowy
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.start import podlacz_start, wpis_z_configu
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

NAZWA_BLOKADY = "strona.blokada"
NAZWA_STANU = "strona.json"
NAGLOWEK_KLUCZA = "X-Klucz-Okna"
# Bilet jest krótki, żeby podsłuchany adres z pliku lub listy procesów szybko tracił wartość.
ZYCIE_BILETU_S = 60.0
CZAS_STARTU_S = 10.0
KLUCZ_KOPII = "rdzen.kopia_zrob"
_DALEJ_KOPII = "Polecenie wykonuje się dalej, a kopia powstanie przy następnym starcie."
_LOG = logging.getLogger(__name__)

ODMOWA_NIE_WSTALA = OpisOdmowy(
    kod="strona.nie_wstala",
    komunikat="Nie udało się uruchomić strony lokalnej.",
    co_dalej="Zamknij inne okna programu i uruchom go ponownie.",
    pole=None,
    przepisy=(),
)
ODMOWA_JUZ_DZIALA = OpisOdmowy(
    kod="strona.nie_wstala",
    komunikat="Strona lokalna już działa.",
    co_dalej="Użyj otwartego okna albo zakończ działający program.",
    pole=None,
    przepisy=(),
)
ODMOWA_ZLY_BILET = OpisOdmowy(
    kod="strona.zly_bilet",
    komunikat="Bilet jest już użyty albo stracił ważność.",
    co_dalej="Otwórz program ponownie, żeby dostać nowy bilet.",
    pole=None,
    przepisy=(),
)


def _strona_startu(adres: str) -> str:
    # Strona bez skryptu: przejście robi znacznik meta, bo CSP nie wpuszcza skryptu inline.
    cel = html.escape(adres, quote=True)
    return (
        "<!doctype html>\n"
        '<html lang="pl">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f'<meta http-equiv="refresh" content="0; url={cel}">\n'
        "<title>eLiczydło</title>\n"
        "</head>\n"
        "<body>\n"
        f'<p><a href="{cel}">Otwórz program</a></p>\n'
        "</body>\n"
        "</html>\n"
    )


class Bilety:
    """Jednorazowe bilety wejścia, ważne `ZYCIE_BILETU_S` sekund od wydania."""

    def __init__(self, teraz: Callable[[], float] = time.monotonic) -> None:
        self._teraz = teraz
        self._zamek = threading.Lock()
        self._wydane: dict[str, float] = {}

    def wydaj(self) -> str:
        # 32 losowe bajty: bilet nie da się odgadnąć, a adres nie zawiera hasła.
        bilet = secrets.token_urlsafe(32)
        with self._zamek:
            teraz = self._teraz()
            self._wydane = {b: t for b, t in self._wydane.items() if teraz - t < ZYCIE_BILETU_S}
            self._wydane[bilet] = teraz
        return bilet

    def zuzyj(self, bilet: str) -> bool:
        # Bilet usuwa się przy każdej próbie, także przeterminowany, więc drugie wejście zawsze odmawia.
        with self._zamek:
            wydany = self._wydane.pop(bilet, None)
            teraz = self._teraz()
        return wydany is not None and teraz - wydany < ZYCIE_BILETU_S


class Koniec:
    """Koniec strony lokalnej: zdarzenie i kod wyjścia, który dostaje ramka okna.

    Kod 0 to zwykłe zamknięcie. Kody 21 i 22 wysyła `podlacz_start` po zapisie ustawień albo po wyborze
    dotychczasowego programu, a `okno/wybor.py` je obsługuje.
    """

    def __init__(self) -> None:
        self._zdarzenie = threading.Event()
        self._kod = 0

    def zakoncz(self, kod: int = 0) -> None:
        self._kod = kod
        self._zdarzenie.set()

    def czekaj(self) -> int:
        self._zdarzenie.wait()
        return self._kod


class SesjeLokalne:
    """Sesje z biletu w magazynie aplikacji, tym samym, który czytają straże."""

    def __init__(self, magazyn: dict[str, Tozsamosc]) -> None:
        self._magazyn = magazyn

    def otworz(self, osoba: str, firma_id: str) -> str:
        # Klucz sesji trafia do ciasteczka, a token CSRF jest osobny i związany z tą sesją.
        # Pusty `firma_id` znaczy, że start nie wskazał firmy, więc wybiera się ją na liście.
        klucz = secrets.token_urlsafe(32)
        self._magazyn[klucz] = Tozsamosc(osoba=osoba, firma_id=firma_id, csrf=secrets.token_urlsafe(32))
        return klucz


@dataclasses.dataclass(frozen=True, slots=True)
class FirmaStartowa:
    """Firma z `--config` albo kod powodu, dla którego lista firm pokazuje komunikat."""

    wpis: WpisFirmy | None
    powod: str


BRAK_FIRMY = FirmaStartowa(wpis=None, powod="")


def _firma_startowa(ust: UstawieniaStrony) -> FirmaStartowa:
    """Firma z `--config`: wpis rejestru z tą samą ścieżką, a gdy go nie ma, dopisanie w trybie lokalnym.

    Nieczytelny config nie zatrzymuje startu, tylko listę firm z powodem. Uszkodzony rejestr też nie, bo lista
    firm pokazuje jego odmowę.
    """
    if ust.config is None:
        return BRAK_FIRMY
    try:
        wpis = wpis_z_configu(ust.config.resolve())
    except Odmowa:
        return FirmaStartowa(wpis=None, powod=POWOD_CONFIG_NIECZYTELNY)
    try:
        rejestr = wczytaj_rejestr(ust.rejestr)
    except Odmowa:
        return BRAK_FIRMY
    # Porównanie po rozwiązaniu ścieżki, bo rejestr może wskazywać config przez dowiązanie.
    for znany in rejestr:
        if znany.config.resolve() == wpis.config:
            return FirmaStartowa(wpis=znany, powod="")
    # Ten sam NIP pod innym configiem to błąd do poprawienia, a nie drugi wpis tej samej firmy.
    if any(znany.id == wpis.id for znany in rejestr):
        return FirmaStartowa(wpis=None, powod=POWOD_NIP_W_INNYM_CONFIGU)
    # Kopia jest tylko do odczytu, więc rejestru nie rusza.
    if ust.tryb is not Tryb.LOKALNY:
        return FirmaStartowa(wpis=None, powod=POWOD_CONFIG_POZA_REJESTREM)
    dopisz_firme(ust.rejestr, wpis)
    return FirmaStartowa(wpis=wpis, powod="")


def uruchom_lokalna(
    ust: UstawieniaStrony, nowe_ksiegi: bool, wejscie: BinaryIO, wyjscie: TextIO
) -> int:
    """Startuje serwer i czeka na zamknięcie wejścia albo `POST /zakoncz`.

    Bazy firmy tu nie otwiera; baza otwiera się dopiero przy pierwszym żądaniu.
    """
    if ust.stan is None:
        raise ValueError("strona lokalna wymaga katalogu stanu")
    stan = ust.stan
    stan.mkdir(mode=0o700, parents=True, exist_ok=True)
    blokada = _zajmij_blokade(stan / NAZWA_BLOKADY)
    if blokada is None:
        _wypisz(wyjscie, {"wersja": 1, "odmowa": _slownik_odmowy(ODMOWA_JUZ_DZIALA)})
        return 1
    try:
        return _prowadz(ust, nowe_ksiegi, wejscie, wyjscie, stan)
    finally:
        blokada.close()


def zakoncz_dzialajaca(stan: Path, czekaj_s: float) -> int:
    """Prosi działający proces o koniec. Kod 0 po zakończeniu albo gdy go nie ma, 3 po upływie czasu."""
    stan.mkdir(mode=0o700, parents=True, exist_ok=True)
    koniec = time.monotonic() + czekaj_s
    poproszono = False
    while True:
        blokada = _zajmij_blokade(stan / NAZWA_BLOKADY)
        if blokada is not None:
            blokada.close()
            return 0
        if not poproszono:
            poproszono = _popros_o_koniec(stan)
        if time.monotonic() >= koniec:
            return 3
        time.sleep(0.1)


def main(argv: list[str]) -> int:
    ns = _parser().parse_args(argv)
    stan = _katalog_stanu()
    if ns.zakoncz_dzialajaca:
        return zakoncz_dzialajaca(stan, ns.czekaj)
    ust = UstawieniaStrony(
        tryb=Tryb.KOPIA if ns.kopia else Tryb.LOKALNY,
        rejestr=_katalog_okna() / "podmioty.toml",
        config=None if ns.config is None else Path(ns.config),
        # Adres znany dopiero po przydziale portu, więc uruchom_lokalna go uzupełnia.
        origin="",
        stan=stan,
        zegar=Zegar(),
    )
    # Wejście bez bufora: wątek czekający na nim trzymałby blokadę bufora, a interpreter przy wyjściu przerwałby proces
    # sygnałem i ramka nie dostałaby kodu, po którym uruchamia dotychczasowy program albo wraca do wyboru.
    wejscie = open(sys.stdin.fileno(), "rb", buffering=0, closefd=False)
    return uruchom_lokalna(ust, ns.nowe_ksiegi, wejscie, sys.stdout)


def _kopie_dzienne(ust: UstawieniaStrony, stop: threading.Event, sr: Srodowisko) -> None:
    """Dzienna kopia każdej firmy NOWA. Z `raz_dziennie` dzisiejsza udana kopia wystarcza, więc kopia jest najwyżej jedna dziennie.

    Zlecenie idzie zwykłą drogą operacji, żeby blokada polecenia i dziennik działały tak jak przy innych wejściach.
    Odmowa albo wyjątek jednej firmy idzie do logu i nie przerywa kolejnych. Ustawienie `stop` nie zaczyna następnej firmy.
    """
    try:
        configi = configi_do_zadan(ust)
    except Odmowa as blad:
        _LOG.warning("Dzienna kopia się nie udała: %s. %s", blad.komunikat.rstrip("."), _DALEJ_KOPII)
        return
    for config in configi:
        if stop.is_set():
            return
        try:
            wynik = wykonaj(
                sr,
                Zlecenie(
                    config=config,
                    wykonawca=Wykonawca(osoba=_osoba_systemu(), wejscie=Wejscie.WORKER),
                    op=sr.rejestr.operacja(KLUCZ_KOPII),
                    dane=ZrobKopie(raz_dziennie=True),
                    id_polecenia=sr.nowe_id(),
                ),
            )
        except Exception:
            _LOG.exception("Dzienna kopia firmy z configu %s się nie udała. %s", config, _DALEJ_KOPII)
            continue
        if wynik.odmowa is not None:
            _LOG.warning(
                "Dzienna kopia firmy z configu %s się nie udała: %s. %s",
                config,
                wynik.odmowa.komunikat.rstrip("."),
                _DALEJ_KOPII,
            )


def _prowadz(ust: UstawieniaStrony, nowe_ksiegi: bool, wejscie: BinaryIO, wyjscie: TextIO, stan: Path) -> int:
    # Firmę z configu ustala się przed startem serwera, żeby zadania w tle już widziały rejestr po dopisaniu.
    firma = _firma_startowa(ust)
    # Start z configu omija wybór firmy na liście, więc znacznik uzupełnia się tu, tak jak przy otwarciu firmy.
    # Kopia tego nie robi, bo jej config może wskazywać cudzy dysk.
    if firma.wpis is not None and ust.tryb is not Tryb.KOPIA:
        _uzupelnij_znacznik(firma.wpis)
    try:
        gniazdo = _gniazdo_petli_zwrotnej()
    except OSError:
        _wypisz(wyjscie, {"wersja": 1, "odmowa": _slownik_odmowy(ODMOWA_NIE_WSTALA)})
        return 1
    adres = f"http://127.0.0.1:{gniazdo.getsockname()[1]}"
    ust = dataclasses.replace(ust, origin=adres)
    sr = srodowisko_strony(ust, srodowisko_programu())
    bilety = Bilety()
    klucz = secrets.token_urlsafe(32)
    koniec = Koniec()
    app = zbuduj_lokalna(ust, sr, bilety, klucz, koniec, firma=firma, nowe_ksiegi=nowe_ksiegi)
    # Bilet jest w adresie żądania, więc serwer i dziennik dostępu ustawia wspólny moduł dziennika.
    serwer = serwer_uvicorn(app)
    watek_serwera = threading.Thread(
        target=functools.partial(serwer.run, sockets=[gniazdo]),
        name="strona-lokalna-serwer",
        daemon=True,
    )
    watek_serwera.start()
    if not _czekaj_na_start(serwer, watek_serwera):
        serwer.should_exit = True
        watek_serwera.join()
        gniazdo.close()
        _wypisz(wyjscie, {"wersja": 1, "odmowa": _slownik_odmowy(ODMOWA_NIE_WSTALA)})
        return 1
    zadania_stop = threading.Event()
    zadania = threading.Thread(
        target=wykonuj_zadania,
        args=(lambda: configi_do_zadan(ust), zadania_stop, sr),
        name="strona-lokalna-zadania",
    )
    # Kopia dzienna działa we własnym wątku, bo trwa długo i w wątku zadań opóźniłaby zlecenia wszystkich firm.
    kopie = threading.Thread(
        target=_kopie_dzienne,
        args=(ust, zadania_stop, sr),
        name="strona-lokalna-kopia",
    )
    # Kopia tylko do odczytu nie wykonuje zadań, bo wykonanie zapisałoby w bazie firmy z configu
    if ust.tryb is not Tryb.KOPIA:
        zadania.start()
        kopie.start()
    try:
        _zapisz_stan(stan / NAZWA_STANU, os.getpid(), adres, klucz)
        _wypisz(wyjscie, {"wersja": 1, "adres": adres, "wejscie": f"/start?bilet={bilety.wydaj()}"})
        threading.Thread(
            target=_czekaj_na_zamkniecie,
            args=(wejscie, koniec),
            name="strona-lokalna-wejscie",
            daemon=True,
        ).start()
        kod = koniec.czekaj()
    finally:
        # Najpierw serwer przestaje brać żądania, potem zaczęte zadania kończą się i zapisują wynik.
        serwer.should_exit = True
        watek_serwera.join()
        zadania_stop.set()
        if ust.tryb is not Tryb.KOPIA:
            zadania.join()
            kopie.join()
        (stan / NAZWA_STANU).unlink(missing_ok=True)
    return kod


def zbuduj_lokalna(
    ust: UstawieniaStrony,
    sr: Srodowisko,
    bilety: Bilety,
    klucz: str,
    koniec: Koniec,
    *,
    ekrany: tuple[Ekran, ...] = EKRANY,
    firma: FirmaStartowa = BRAK_FIRMY,
    nowe_ksiegi: bool = False,
) -> FastAPI:
    """Aplikacja strony lokalnej. Program i testy przepływu składają ją tą samą drogą.

    `podlacz_start` jest tylko w trybie LOKALNY; w kopii trasy nie istnieją i sam go nie montuje.
    """
    app = utworz(ust, sr, ekrany=ekrany)
    sesje = SesjeLokalne(app.state.sesje)
    podlacz_operacje(app, ust, sr)
    podlacz_start(app, ust, koniec.zakoncz)
    podlacz_dotychczasowy(app, ust, koniec.zakoncz)
    podlacz_przelaczenie(app, ust, koniec.zakoncz)
    _podlacz_trasy(app, ust, bilety, sesje, klucz, koniec.zakoncz, firma, nowe_ksiegi)
    return app


class _WejsciaZKluczem:
    """Wejścia z kluczem w nagłówku zamiast sesji: zamknięcie i nowy bilet dla wiersza poleceń.

    Działają przed strazami, bo te wymagają ciasteczka sesji, a wiersz poleceń go nie ma. Obcy `Origin` odpada
    tak jak w `straz_origin`, a adres Host sprawdza `straz_hosta`. Bilet wydaje się tylko z kluczem. `/zakoncz` bez
    klucza idzie dalej: przycisk z ramki kończy program przez sesję i token CSRF.
    """

    def __init__(self, app: ASGIApp, *, klucz: str, origin: str, bilety: Bilety, zamknij: Callable[[], None]) -> None:
        self.app = app
        self.klucz = klucz.encode("ascii")
        self.netloc = urlsplit(origin).netloc.encode("ascii")
        self.origin = origin.encode("ascii")
        self.bilety = bilety
        self.zamknij = zamknij

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in ("/zakoncz", "/bilet"):
            await self.app(scope, receive, send)
            return
        naglowki: dict[bytes, bytes] = dict(scope["headers"])
        if naglowki.get(b"host") != self.netloc:
            await self.app(scope, receive, send)
            return
        pochodzenie = naglowki.get(b"origin")
        if pochodzenie is not None and pochodzenie != self.origin:
            await Response(status_code=403)(scope, receive, send)
            return
        podany = naglowki.get(NAGLOWEK_KLUCZA.lower().encode("ascii"), b"")
        # Porównanie w stałym czasie, żeby czas odpowiedzi nie zdradzał prefiksu klucza.
        klucz_zgodny = hmac.compare_digest(podany, self.klucz)
        if scope["path"] == "/bilet":
            if not klucz_zgodny:
                await Response(status_code=403)(scope, receive, send)
                return
            await JSONResponse({"wejscie": f"/start?bilet={self.bilety.wydaj()}"})(scope, receive, send)
            return
        if not klucz_zgodny:
            await self.app(scope, receive, send)
            return
        self.zamknij()
        await Response(status_code=202)(scope, receive, send)


def _podlacz_trasy(
    app: FastAPI,
    ust: UstawieniaStrony,
    bilety: Bilety,
    sesje: SesjeLokalne,
    klucz: str,
    zamknij: Callable[[], None],
    firma: FirmaStartowa = BRAK_FIRMY,
    nowe_ksiegi: bool = False,
) -> None:
    # Wiersz poleceń zamyka program i pyta o bilet z kluczem w nagłówku, bez ciasteczka. Musi to być przed strazami sesji.
    app.add_middleware(_WejsciaZKluczem, klucz=klucz, origin=ust.origin, bilety=bilety, zamknij=zamknij)

    @app.get("/start")
    def start(request: Request) -> Response:
        if not bilety.zuzyj(request.query_params.get("bilet", "")):
            return strona_odmowy(request, ODMOWA_ZLY_BILET, 403)
        odpowiedz = HTMLResponse(
            _strona_startu(_adres_po_starcie(ust, firma, nowe_ksiegi)), headers={"Referrer-Policy": "no-referrer"}
        )
        # Ciasteczko bez `Secure`: strona lokalna działa po zwykłym http na pętli zwrotnej.
        odpowiedz.set_cookie(
            nazwa_ciastka(ust.tryb),
            sesje.otworz(_osoba_systemu(), "" if firma.wpis is None else firma.wpis.id),
            httponly=True,
            samesite="strict",
            path="/",
        )
        return odpowiedz

    @app.post("/zakoncz")
    def zakoncz() -> Response:
        # Tu trafia przycisk z nagłówka. Straże już sprawdziły sesję i token CSRF, a wiersz poleceń idzie wcześniej.
        zamknij()
        return HTMLResponse("<!doctype html><meta charset=\"utf-8\"><p>Program został zakończony. Kartę można zamknąć.</p>")


def _adres_po_starcie(ust: UstawieniaStrony, firma: FirmaStartowa, nowe_ksiegi: bool) -> str:
    # Kopia nie czyta stanu bazy z configu, więc przekierowanie firmy jej nie dotyczy i wraca na `/`.
    if firma.powod:
        return f"/firmy?powod={firma.powod}"
    if firma.wpis is None or ust.tryb is Tryb.KOPIA:
        return "/"
    # Ramka wskazuje nowe księgi po przełączeniu albo przy zleceniu, a wynik stoi na tym ekranie, nie na przekierowaniu firmy
    if nowe_ksiegi and ust.tryb is Tryb.LOKALNY:
        return f"/firmy/{firma.wpis.id}/nowe-ksiegi"
    return przekierowanie_firmy(firma.wpis) or "/"


def _osoba_systemu() -> str:
    # Strona lokalna działa na koncie użytkownika systemu, więc tożsamością jest on.
    return getpass.getuser()


def _czekaj_na_start(serwer: uvicorn.Server, watek: threading.Thread) -> bool:
    limit = time.monotonic() + CZAS_STARTU_S
    while not serwer.started:
        if not watek.is_alive() or time.monotonic() > limit:
            return False
        time.sleep(0.01)
    return True


def _czekaj_na_zamkniecie(wejscie: BinaryIO, koniec: Koniec) -> None:
    # Zamknięcie standardowego wejścia to sygnał od ramki; przychodzące bajty są ignorowane. Kod 0: zwykłe zamknięcie.
    while wejscie.read(4096):
        pass
    koniec.zakoncz()


def _gniazdo_petli_zwrotnej() -> socket.socket:
    gniazdo = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Port 0 prosi system o wolny port, a adres 127.0.0.1 odcina dostęp z sieci.
        gniazdo.bind(("127.0.0.1", 0))
    except OSError:
        gniazdo.close()
        raise
    return gniazdo


def _popros_o_koniec(stan: Path) -> bool:
    try:
        dane = json.loads((stan / NAZWA_STANU).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(dane, dict):
        return False
    adres = dane.get("adres")
    klucz = dane.get("klucz")
    if not isinstance(adres, str) or not isinstance(klucz, str):
        return False
    try:
        odpowiedz = httpx.post(f"{adres}/zakoncz", headers={NAGLOWEK_KLUCZA: klucz}, timeout=5.0)
    except httpx.HTTPError:
        return False
    return odpowiedz.status_code == 202


def _zajmij_blokade(sciezka: Path) -> BinaryIO | None:
    """Blokada żyje, dopóki proces trzyma plik; system zwalnia ją sam, gdy proces zginie."""
    fd = os.open(sciezka, os.O_RDWR | os.O_CREAT, 0o600)
    plik = os.fdopen(fd, "r+b")
    if _zablokuj(plik):
        return plik
    plik.close()
    return None


def _zablokuj(plik: BinaryIO) -> bool:
    if sys.platform == "win32":
        import msvcrt

        # msvcrt blokuje bajt pod bieżącą pozycją, więc zawsze bajt 0.
        plik.seek(0)
        try:
            msvcrt.locking(plik.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as blad:
            if blad.errno in (errno.EACCES, errno.EDEADLK):
                return False
            raise
        return True

    import fcntl

    try:
        fcntl.flock(plik.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _zapisz_stan(sciezka: Path, pid: int, adres: str, klucz: str) -> None:
    dane = json.dumps({"pid": pid, "adres": adres, "klucz": klucz}, separators=(",", ":"))
    # Zapis przez plik tymczasowy: ramka nigdy nie przeczyta połowy JSON-a.
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    fd = os.open(tymczasowy, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as plik:
        plik.write(dane)
    os.replace(tymczasowy, sciezka)


def _wypisz(wyjscie: TextIO, obiekt: dict[str, object]) -> None:
    wyjscie.write(json.dumps(obiekt, separators=(",", ":")) + "\n")
    wyjscie.flush()


def _slownik_odmowy(opis: OpisOdmowy) -> dict[str, object]:
    return {"kod": opis.kod, "komunikat": opis.komunikat, "co_dalej": opis.co_dalej}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eliczydlo strona-lokalna", allow_abbrev=False)
    parser.add_argument("--config", metavar="PLIK")
    parser.add_argument("--nowe-ksiegi", action="store_true")
    parser.add_argument("--kopia", action="store_true")
    parser.add_argument("--zakoncz-dzialajaca", action="store_true")
    parser.add_argument("--czekaj", type=float, default=0.0, metavar="SEKUNDY")
    return parser


def _katalog_stanu() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "eliczydlo-okno"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "eliczydlo"


def _katalog_okna() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "eliczydlo"
    return Path.home() / ".eliczydlo"
