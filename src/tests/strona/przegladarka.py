"""Bezgłowe Chromium sterowane DevTools Protocol na łączu `--remote-debugging-pipe`.

Ten sam sposób co `scripts/zrzuty_strony.py`, tyle że bez jego aplikacji i bez pakietów
spoza biblioteki standardowej. Polecenia idą na deskryptor 3 procesu, odpowiedzi wracają
z deskryptora 4, a każda wiadomość to JSON zakończony bajtem zerowym. Każdy test ma
własny profil i własny proces.

Czas: wszystko mierzy się zegarem monotonicznym albo wirtualnym zegarem strony, nigdy
zegarem ściennym maszyny. Zegar strony przesuwa test, a nie czekanie.
"""

from __future__ import annotations

import json
import os
import select
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

#: Bity modyfikatorów z DevTools Protocol (Input.dispatchKeyEvent).
ALT, CTRL, META, SHIFT = 1, 2, 4, 8

#: Zdarzenie wysłane z przeglądarki do serwera testowego.
@dataclass(frozen=True, slots=True)
class Zapytanie:
    sciezka: str
    htmx: bool
    cialo: str


@dataclass(frozen=True, slots=True)
class Odpowiedz:
    status: int
    tresc: bytes
    naglowki: tuple[tuple[str, str], ...]


def czekaj(warunek: Callable[[], bool], limit_s: float = 5.0) -> None:
    """Odpytuje warunek do skutku. Miara to zegar monotoniczny, nie czas ścienny."""
    koniec = time.monotonic() + limit_s
    while not warunek():
        if time.monotonic() > koniec:
            raise TimeoutError("Warunek nie spełnił się w czasie.")
        time.sleep(0.05)


class Serwer:
    """Lokalny serwer strony testowej: pliki z katalogu, POST rejestrowany, odpowiedź z mapy.

    Bez zgłoszonej odpowiedzi POST dostaje 204, czyli brak podmiany po stronie htmx.
    """

    def __init__(self, katalog: Path) -> None:
        self.katalog = katalog
        self.zapytania: list[Zapytanie] = []
        # Ścieżki wszystkich żądań GET, także tych z pliku, więc widać przejście na inną stronę
        self.odwiedzone: list[str] = []
        self._odpowiedzi: dict[str, Odpowiedz] = {}
        zapytania = self.zapytania
        odwiedzone = self.odwiedzone
        odpowiedzi = self._odpowiedzi

        class Obsluga(SimpleHTTPRequestHandler):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, directory=str(katalog), **kwargs)

            def do_POST(self) -> None:  # noqa: N802 - nazwa z biblioteki standardowej
                dlugosc = int(self.headers.get("Content-Length", "0"))
                cialo = self.rfile.read(dlugosc).decode("utf-8", "replace")
                zapytania.append(Zapytanie(self.path, self.headers.get("HX-Request") == "true", cialo))
                self._odeslij(odpowiedzi.get(self.path, Odpowiedz(204, b"", ())))

            def do_GET(self) -> None:  # noqa: N802 - nazwa z biblioteki standardowej
                odwiedzone.append(self.path)
                odpowiedz = odpowiedzi.get(self.path)
                if odpowiedz is None:
                    super().do_GET()
                else:
                    self._odeslij(odpowiedz)

            def _odeslij(self, odpowiedz: Odpowiedz) -> None:
                self.send_response(odpowiedz.status)
                for nazwa, wartosc in odpowiedz.naglowki:
                    self.send_header(nazwa, wartosc)
                self.send_header("Content-Length", str(len(odpowiedz.tresc)))
                self.end_headers()
                self.wfile.write(odpowiedz.tresc)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._serwer = ThreadingHTTPServer(("127.0.0.1", 0), Obsluga)
        threading.Thread(target=self._serwer.serve_forever, daemon=True).start()

    def adres(self, sciezka: str) -> str:
        return f"http://127.0.0.1:{self._serwer.server_port}{sciezka}"

    def strona(self, nazwa: str, html: str) -> str:
        (self.katalog / nazwa).write_text(html, encoding="utf-8")
        return self.adres("/" + nazwa)

    def odpowiedz(
        self,
        sciezka: str,
        status: int,
        tresc: str | bytes,
        naglowki: tuple[tuple[str, str], ...] = (),
    ) -> None:
        bajty = tresc.encode("utf-8") if isinstance(tresc, str) else tresc
        self._odpowiedzi[sciezka] = Odpowiedz(status, bajty, naglowki)

    def zamknij(self) -> None:
        self._serwer.shutdown()
        self._serwer.server_close()


class Przegladarka:
    def __init__(self, chromium: str, profil: Path) -> None:
        do_chromium, self._zapis = os.pipe()
        self._odczyt, z_chromium = os.pipe()
        log = os.open(profil / "chromium.log", os.O_WRONLY | os.O_CREAT, 0o600)
        argumenty = [
            chromium,
            "--headless",
            "--remote-debugging-pipe",
            f"--user-data-dir={profil}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--hide-scrollbars",
            "--lang=pl-PL",
            "--enable-blink-features=LangAttributeAwareFormControlUI",
        ]
        # Chromium odmawia piaskownicy procesów jako root, więc na takim koncie jej wyłączamy
        if os.geteuid() == 0:
            argumenty.append("--no-sandbox")
        self._pid = os.posix_spawn(
            chromium,
            argumenty,
            {**os.environ, "LANG": "pl_PL.UTF-8", "LANGUAGE": "pl"},
            file_actions=[
                (os.POSIX_SPAWN_DUP2, do_chromium, 3),
                (os.POSIX_SPAWN_DUP2, z_chromium, 4),
                (os.POSIX_SPAWN_DUP2, log, 1),
                (os.POSIX_SPAWN_DUP2, log, 2),
            ],
        )
        for fd in (do_chromium, z_chromium, log):
            os.close(fd)
        self._bufor = b""
        self._licznik = 0
        # Pierwszy start na świeżej maszynie ładuje przeglądarkę z dysku i bywa dłuższy
        cel = self.wyslij("Target.createTarget", {"url": "about:blank"}, limit_s=120)["targetId"]
        self._sesja = self.wyslij("Target.attachToTarget", {"targetId": cel, "flatten": True})[
            "sessionId"
        ]
        self.strona("Page.enable")
        # Polska lokalizacja karty, żeby pola daty pokazywały DD.MM.RRRR jak w programie
        self.strona("Emulation.setLocaleOverride", {"locale": "pl-PL"})

    def _czytaj(self, limit_s: float) -> dict[str, Any]:
        koniec = time.monotonic() + limit_s
        while b"\0" not in self._bufor:
            zostalo = koniec - time.monotonic()
            gotowe, _, _ = select.select([self._odczyt], [], [], max(zostalo, 0))
            if not gotowe:
                raise TimeoutError("Chromium nie odpowiedziało w czasie.")
            porcja = os.read(self._odczyt, 1 << 20)
            if not porcja:
                raise RuntimeError("Chromium zamknęło łącze.")
            self._bufor += porcja
        wiadomosc, _, self._bufor = self._bufor.partition(b"\0")
        wynik: dict[str, Any] = json.loads(wiadomosc)
        return wynik

    def wyslij(
        self,
        metoda: str,
        parametry: dict[str, Any] | None = None,
        *,
        sesja: str | None = None,
        limit_s: float = 30,
    ) -> dict[str, Any]:
        self._licznik += 1
        polecenie: dict[str, Any] = {"id": self._licznik, "method": metoda, "params": parametry or {}}
        if sesja is not None:
            polecenie["sessionId"] = sesja
        os.write(self._zapis, json.dumps(polecenie).encode("utf-8") + b"\0")
        while True:
            wiadomosc = self._czytaj(limit_s)
            if wiadomosc.get("id") == self._licznik:
                if "error" in wiadomosc:
                    raise RuntimeError(f"{metoda}: {wiadomosc['error']}")
                odpowiedz: dict[str, Any] = wiadomosc.get("result", {})
                return odpowiedz

    def strona(self, metoda: str, parametry: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.wyslij(metoda, parametry, sesja=self._sesja)

    def js(self, wyrazenie: str) -> Any:
        wynik = self.strona(
            "Runtime.evaluate", {"expression": wyrazenie, "returnByValue": True, "awaitPromise": True}
        )
        if "exceptionDetails" in wynik:
            raise RuntimeError(f"JavaScript: {wynik['exceptionDetails']}")
        return wynik.get("result", {}).get("value")

    def czekaj_js(self, wyrazenie: str, limit_s: float = 5.0) -> None:
        czekaj(lambda: bool(self.js(wyrazenie)), limit_s)

    def ustaw_widok(self, szerokosc: int, wysokosc: int) -> None:
        self.strona(
            "Emulation.setDeviceMetricsOverride",
            {"width": szerokosc, "height": wysokosc, "deviceScaleFactor": 1, "mobile": False},
        )

    def dodaj_skrypt_przed_strona(self, zrodlo: str) -> None:
        """Skrypt działa przed skryptami strony, więc może podmienić zegar, którego używa htmx."""
        self.strona("Page.addScriptToEvaluateOnNewDocument", {"source": zrodlo})

    def idz(self, adres: str) -> None:
        wynik = self.strona("Page.navigate", {"url": adres})
        if wynik.get("errorText"):
            raise RuntimeError(f"Nawigacja do {adres}: {wynik['errorText']}")
        self.czekaj_js("document.readyState === 'complete'", limit_s=15)

    def klawisz(self, klucz: str, kod_windows: int, *, modyfikatory: int = 0) -> None:
        """Naciśnięcie i puszczenie klawisza w miejscu fokusu.

        Enter dostaje tekst `\\r`, bo bez niego przeglądarka nie wysyła formularza przez pole.
        """
        tekst = "\r" if klucz == "Enter" else ""
        wspolne = {
            "key": klucz,
            "code": klucz,
            "windowsVirtualKeyCode": kod_windows,
            "modifiers": modyfikatory,
        }
        self.strona("Input.dispatchKeyEvent", {"type": "keyDown", "text": tekst, **wspolne})
        self.strona("Input.dispatchKeyEvent", {"type": "keyUp", **wspolne})

    def zamknij(self) -> None:
        try:
            self.wyslij("Browser.close")
        except (RuntimeError, TimeoutError, OSError):
            pass
        os.waitpid(self._pid, 0)
        os.close(self._zapis)
        os.close(self._odczyt)
