"""Zrzuty strony (FastAPI, HTMX) na fikcyjnej firmie — odpowiednik
`zrzuty_gui.py` dla przeglądarki.

    cd src && python scripts/zrzuty_strony.py [KATALOG]

Domyślne wyjście: `docs/zrzuty/` w korzeniu repo, pliki z przedrostkiem
`strona-`. Inny katalog: podaj go pierwszym argumentem.

Skrypt:

1. zakłada w katalogu tymczasowym tę samą fikcyjną JDG co `zrzuty_gui.py`
   (`_zrzuty_dane`), z sekcją `[web]` i własnym rejestrem podmiotów;
2. zakłada konto strony z hasłem i drugim składnikiem TOTP, tak jak testy
   strony (`tests/web/pomocnicze.zaloz_konto`), z kluczami losowanymi na
   to jedno uruchomienie;
3. uruchamia aplikację (`web.aplikacja.utworz_aplikacje`) pod uvicorn na
   `127.0.0.1` w wątku tego procesu;
4. steruje bezgłowym Chromium przez DevTools Protocol na łączu
   `--remote-debugging-pipe` (sama biblioteka standardowa, bez pakietów
   spoza projektu): loguje się formularzem (hasło, potem kod TOTP),
   przechodzi po ekranach i zapisuje zrzuty obszaru strony.

Kadr obejmuje wyłącznie stronę: Chromium pracuje bez okna, więc na zrzut
nie trafia pasek adresu ani nic z pulpitu. Nic nie wychodzi do sieci poza
`127.0.0.1`; piaskownica znika po zakończeniu.

Nagłówek `X-Real-IP` ustawia sam skrypt (na serwerze robi to Caddy, a
strona bez niego odmawia logowania). Ciasteczka sesji mają flagę `Secure`;
Chromium przyjmuje je z `http://127.0.0.1`, bo traktuje ten adres jak
bezpieczny kontekst.

Przeglądarka: `/usr/bin/chromium` albo ścieżka ze zmiennej `CHROMIUM`.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import select
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

KORZEN_REPO = Path(__file__).resolve().parents[2]
DOMYSLNE_WYJSCIE = KORZEN_REPO / "docs" / "zrzuty"
WYJSCIE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DOMYSLNE_WYJSCIE
PIASKOWNICA = Path(tempfile.mkdtemp(prefix="zrzuty-strony-"))

# Rejestr podmiotów w piaskownicy: bez tego aplikacja czytałaby rejestr
# użytkownika tej maszyny.
os.environ["ELICZYDLO_REJESTR"] = str(PIASKOWNICA / "podmioty.toml")

import pyotp  # noqa: E402
import uvicorn  # noqa: E402

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.konta import magazyn  # noqa: E402
from eliczydlo.uslugi import rejestr_podmiotow  # noqa: E402
from eliczydlo.web.auth import konto as auth_konto  # noqa: E402
from eliczydlo.web.auth import totp  # noqa: E402
from eliczydlo.web.aplikacja import utworz_aplikacje  # noqa: E402
from eliczydlo.web.ustawienia import UstawieniaWeb, teraz_utc, ustawienia_kont  # noqa: E402

# Import bez kropki: `scripts/` nie jest pakietem (patrz `_zrzuty_stany.py`).
import _zrzuty_dane  # noqa: E402
import _zrzuty_kontrola  # noqa: E402

LOGIN = "jkowalski"
#: Hasło i sekret TOTP żyją tylko w piaskownicy tego uruchomienia.
HASLO = secrets.token_urlsafe(18)
SEKRET_TOTP = pyotp.random_base32()
#: Adres klienta z dokumentacyjnej puli RFC 5737, jak w testach strony.
ADRES_KLIENTA = "203.0.113.5"
SZEROKOSC, WYSOKOSC = 1280, 860
#: Najwyższa wysokość kadru wystawienia faktury. Treść poza oknem się nie rysuje,
#: więc okno dla kadru rośnie do jego wysokości, a kadr nie wychodzi poza ten limit.
MAKS_WYSOKOSC_KADRU = 1000
CHROMIUM = os.environ.get("CHROMIUM", "/usr/bin/chromium")


def _przygotuj_podmiot() -> Path:
    """Config fikcyjnej JDG z sekcją `[web]`, baza z danymi, wpis w rejestrze."""
    (PIASKOWNICA / "dane").mkdir(parents=True)
    tresc = _zrzuty_dane.config_piaskownicy(PIASKOWNICA)
    baza_kont = (PIASKOWNICA / "dane" / "web.db").as_posix()
    # `origin` służy kluczom dostępu (passkey) i linkom rejestracji, których
    # ten skrypt nie używa; musi tylko mieć postać `https://<rp_id>`.
    tresc += f'\n[web]\nbaza_kont = "{baza_kont}"\nrp_id = "localhost"\norigin = "https://localhost"\n'
    plik = PIASKOWNICA / "config.toml"
    plik.write_text(tresc, encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik)
    _zrzuty_dane.zasiej(cfg, cfg.sciezka("baza_danych"))
    rejestr_podmiotow.dopisz(cfg.firma_nip, _zrzuty_dane.NAZWA_FIRMY, plik)
    return plik


def _zaloz_konto(ust: UstawieniaWeb) -> None:
    """Konto z hasłem i TOTP, tak samo jak `tests/web/pomocnicze.zaloz_konto`."""
    conn = magazyn.otworz(ust.konta.baza_kont)
    try:
        teraz = teraz_utc()
        auth_konto.zaloz(conn, LOGIN, HASLO, teraz=teraz)
        konto = magazyn.konto_po_loginie(conn, LOGIN)
        if konto is None:
            raise RuntimeError(f"Konto {LOGIN!r} nie powstało.")
        magazyn.dodaj_drugi_skladnik(
            conn,
            konto.id,
            "totp",
            totp.zaszyfruj(ust.klucz_totp, konto.id, SEKRET_TOTP),
            teraz=teraz,
        )
    finally:
        conn.close()


def _wolny_port() -> int:
    with socket.socket() as gniazdo:
        gniazdo.bind(("127.0.0.1", 0))
        port: int = gniazdo.getsockname()[1]
        return port


def _uruchom_serwer(ust: UstawieniaWeb, port: int) -> uvicorn.Server:
    serwer = uvicorn.Server(
        uvicorn.Config(utworz_aplikacje(ust), host="127.0.0.1", port=port, log_level="warning")
    )
    threading.Thread(target=serwer.run, daemon=True).start()
    koniec = time.monotonic() + 20
    while not serwer.started:
        if time.monotonic() > koniec:
            raise RuntimeError("Serwer strony nie wystartował w 20 s.")
        time.sleep(0.1)
    return serwer


class Przegladarka:
    """Bezgłowe Chromium sterowane DevTools Protocol przez łącze
    `--remote-debugging-pipe`: polecenia idą na deskryptor 3 procesu,
    odpowiedzi i zdarzenia wracają z deskryptora 4, każda wiadomość to JSON
    zakończony bajtem zerowym."""

    def __init__(self, profil: Path) -> None:
        do_chromium, self._zapis = os.pipe()
        self._odczyt, z_chromium = os.pipe()
        log = os.open(PIASKOWNICA / "chromium.log", os.O_WRONLY | os.O_CREAT, 0o600)
        argumenty = [
            CHROMIUM,
            "--headless",
            "--remote-debugging-pipe",
            f"--user-data-dir={profil}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--hide-scrollbars",
            "--lang=pl-PL",
            # Pole daty bierze format z atrybutu `lang` dokumentu
            # (`<html lang="pl">`), a nie z języka interfejsu przeglądarki.
            # Bez tego Chromium bez polskiego pakietu językowego (Debian:
            # `chromium-l10n`) pokazuje daty jako MM/DD/RRRR.
            "--enable-blink-features=LangAttributeAwareFormControlUI",
            f"--window-size={SZEROKOSC},{WYSOKOSC}",
        ]
        # Chromium odmawia piaskownicy procesów jako root; konto bez
        # uprawnień administratora jej nie wyłącza.
        if os.geteuid() == 0:
            argumenty.append("--no-sandbox")
        self._pid = os.posix_spawn(
            CHROMIUM,
            argumenty,
            # Język interfejsu przeglądarki bierze się na Linuksie z `LANG`.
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
        self._zdarzenia: list[dict[str, Any]] = []
        cel = self.wyslij("Target.createTarget", {"url": "about:blank"})["targetId"]
        self._sesja = self.wyslij("Target.attachToTarget", {"targetId": cel, "flatten": True})[
            "sessionId"
        ]
        self.strona("Page.enable")
        self.strona("Network.enable")
        self.strona("Network.setExtraHTTPHeaders", {"headers": {"X-Real-IP": ADRES_KLIENTA}})
        # Polska lokalizacja karty przed pierwszą nawigacją: razem z flagą
        # `LangAttributeAwareFormControlUI` daje daty w polach w postaci DD.MM.RRRR.
        self.strona("Emulation.setLocaleOverride", {"locale": "pl-PL"})
        self.ustaw_wysokosc(WYSOKOSC)

    def ustaw_wysokosc(self, wysokosc: int) -> None:
        self.strona(
            "Emulation.setDeviceMetricsOverride",
            {"width": SZEROKOSC, "height": wysokosc, "deviceScaleFactor": 1, "mobile": False},
        )

    def _czytaj(self, limit_s: float) -> dict[str, Any]:
        koniec = time.monotonic() + limit_s
        while b"\0" not in self._bufor:
            zostalo = koniec - time.monotonic()
            gotowe, _, _ = select.select([self._odczyt], [], [], max(zostalo, 0))
            if not gotowe:
                raise TimeoutError("Chromium nie odpowiedział w czasie.")
            porcja = os.read(self._odczyt, 1 << 20)
            if not porcja:
                raise RuntimeError(
                    f"Chromium zamknął łącze; dziennik: {PIASKOWNICA / 'chromium.log'}"
                )
            self._bufor += porcja
        wiadomosc, _, self._bufor = self._bufor.partition(b"\0")
        wynik: dict[str, Any] = json.loads(wiadomosc)
        return wynik

    def wyslij(
        self, metoda: str, parametry: dict[str, Any] | None = None, *, sesja: str | None = None
    ) -> dict[str, Any]:
        self._licznik += 1
        polecenie: dict[str, Any] = {"id": self._licznik, "method": metoda, "params": parametry or {}}
        if sesja is not None:
            polecenie["sessionId"] = sesja
        os.write(self._zapis, json.dumps(polecenie).encode("utf-8") + b"\0")
        while True:
            wiadomosc = self._czytaj(30)
            if wiadomosc.get("id") == self._licznik:
                if "error" in wiadomosc:
                    raise RuntimeError(f"{metoda}: {wiadomosc['error']}")
                odpowiedz: dict[str, Any] = wiadomosc.get("result", {})
                return odpowiedz
            if "method" in wiadomosc:
                self._zdarzenia.append(wiadomosc)

    def strona(self, metoda: str, parametry: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.wyslij(metoda, parametry, sesja=self._sesja)

    def _czekaj_na_zdarzenie(self, metoda: str, limit_s: float = 30) -> None:
        koniec = time.monotonic() + limit_s
        while True:
            for i, zdarzenie in enumerate(self._zdarzenia):
                if zdarzenie.get("method") == metoda and zdarzenie.get("sessionId") == self._sesja:
                    del self._zdarzenia[: i + 1]
                    return
            self._zdarzenia.clear()
            wiadomosc = self._czytaj(max(koniec - time.monotonic(), 0))
            if "method" in wiadomosc:
                self._zdarzenia.append(wiadomosc)

    def js(self, wyrazenie: str) -> Any:
        wynik = self.strona(
            "Runtime.evaluate", {"expression": wyrazenie, "returnByValue": True, "awaitPromise": True}
        )
        if "exceptionDetails" in wynik:
            raise RuntimeError(f"JavaScript: {wynik['exceptionDetails']}")
        return wynik.get("result", {}).get("value")

    def _ustalona(self) -> None:
        """Czeka, aż dokument się wczyta i HTMX skończy doliczanie fragmentów. Po 15 s to błąd."""
        _zrzuty_kontrola.czekaj_ustalona(
            lambda: bool(
                self.js("document.readyState === 'complete' && !document.querySelector('.htmx-request')")
            ),
            time.monotonic,
            time.sleep,
            15,
            opis="Strona nie skończyła wczytywania (HTMX nadal ładuje fragment)",
        )
        time.sleep(0.8)

    def _status_strony(self) -> Any:
        return self.js("(performance.getEntriesByType('navigation')[0] || {}).responseStatus ?? null")

    def idz(self, adres: str) -> None:
        self._zdarzenia.clear()
        wynik = self.strona("Page.navigate", {"url": adres})
        _zrzuty_kontrola.blad_nawigacji(adres, wynik.get("errorText"))
        self._czekaj_na_zdarzenie("Page.loadEventFired")
        self._ustalona()
        _zrzuty_kontrola.sprawdz_odpowiedz(
            urlsplit(adres).path, self._status_strony(), self.js("location.pathname")
        )

    def wyslij_formularz(self, selektor_pola: str) -> None:
        """Wysyła formularz zawierający pole `selektor_pola` i czeka na nową stronę."""
        self._zdarzenia.clear()
        self.js(f"document.querySelector({json.dumps(selektor_pola)}).form.requestSubmit()")
        self._czekaj_na_zdarzenie("Page.loadEventFired")
        self._ustalona()
        _zrzuty_kontrola.sprawdz_status(f"Wysłanie formularza {selektor_pola}", self._status_strony())

    def wpisz(self, pola: dict[str, str]) -> None:
        for selektor, wartosc in pola.items():
            self.js(
                f"(() => {{ const p = document.querySelector({json.dumps(selektor)});"
                f" p.value = {json.dumps(wartosc)};"
                " p.dispatchEvent(new Event('input', {bubbles: true}));"
                " p.dispatchEvent(new Event('change', {bubbles: true})); })()"
            )

    def zrzut(self, plik: Path, *, wysokosc: int = WYSOKOSC) -> None:
        parametry: dict[str, Any] = {"format": "png"}
        if wysokosc != WYSOKOSC:
            parametry["clip"] = {"x": 0, "y": 0, "width": SZEROKOSC, "height": wysokosc, "scale": 1}
        obraz = self.strona("Page.captureScreenshot", parametry)["data"]
        plik.write_bytes(base64.b64decode(obraz))
        print("zrzut:", plik.name)

    def zamknij(self) -> None:
        try:
            self.wyslij("Browser.close")
        except (RuntimeError, TimeoutError, OSError):
            pass
        os.waitpid(self._pid, 0)
        os.close(self._zapis)
        os.close(self._odczyt)


#: Najniższa krawędź pola (`.pole`), która mieści się w limicie wysokości i nie leży
#: wewnątrz żadnego elementu tekstowego ani sterującego, przecinanego granicą.
_JS_WYSOKOSC_KADRU = """(predel => {
    const dol = (el) => el.getBoundingClientRect().bottom + window.scrollY;
    const gora = (el) => el.getBoundingClientRect().top + window.scrollY;
    const przeszkody = [...document.querySelectorAll(
        '.pole, input, select, textarea, button, summary, label, legend, p, h2, h3')];
    let najnizsza = 0;
    for (const pole of document.querySelectorAll('.pole')) {
        const b = dol(pole);
        if (b <= najnizsza || b > predel) continue;
        if (przeszkody.some((el) => gora(el) < b && b < dol(el))) continue;
        najnizsza = b;
    }
    return Math.ceil(najnizsza);
})"""


def _zrzuty(przegladarka: Przegladarka, adres: str, adres_firmy: str) -> list[str]:
    zapisane: list[str] = []

    def zrzut(nazwa: str, *, wysokosc: int = WYSOKOSC) -> None:
        przegladarka.zrzut(WYJSCIE / f"{nazwa}.png", wysokosc=wysokosc)
        zapisane.append(f"{nazwa}.png")

    przegladarka.idz(f"{adres}/logowanie")
    przegladarka.wpisz({"[name=login]": LOGIN, "[name=haslo]": HASLO})
    # Formularz logowania zajmuje górę strony; reszta kadru byłaby pusta.
    zrzut("strona-01-logowanie", wysokosc=520)
    przegladarka.wyslij_formularz("[name=haslo]")
    przegladarka.wpisz({"[name=kod]": pyotp.TOTP(SEKRET_TOTP).now()})
    przegladarka.wyslij_formularz("[name=kod]")
    if przegladarka.js("location.pathname") != "/":
        raise RuntimeError(
            "Logowanie nie doprowadziło do pulpitu: "
            f"{przegladarka.js('location.pathname')} — {przegladarka.js('document.title')}"
        )
    zrzut("strona-02-pulpit")

    przegladarka.idz(f"{adres}/faktury-sprzedaz")
    zrzut("strona-03-faktury-sprzedazy")

    nip, nazwa, adres_klienta = _zrzuty_dane.KLIENT_LOGISTYKA
    ulica, kod_miasto = adres_klienta.split(", ", 1)
    ulica_firmy, kod_miasto_firmy = adres_firmy.split(", ", 1)
    przegladarka.idz(f"{adres}/faktury-sprzedaz/nowa")
    przegladarka.wpisz(
        {
            "#nabywca_nip": nip,
            "#nabywca_nazwa": nazwa,
            "#nabywca_adres_l1": ulica,
            "#nabywca_adres_l2": kod_miasto,
            "#miejsce_wystawienia": "Warszawa",
            "#sprzedawca_adres_l1": ulica_firmy,
            "#sprzedawca_adres_l2": kod_miasto_firmy,
            "[name=poz_nazwa]": "Wdrożenie systemu ewidencji przesyłek",
            "[name=poz_jm]": "usł.",
            "[name=poz_cena_netto]": "9500,00",
        }
    )
    pola = przegladarka.js(
        "(() => { const t = document.querySelector('input[name=tryb_vat][value=vat]');"
        " if (t) { t.checked = true; t.dispatchEvent(new Event('change', {bubbles: true})); }"
        " const s = document.querySelector('input[name^=stawka_][value=\"23\"]');"
        " if (s) { s.checked = true; s.dispatchEvent(new Event('change', {bubbles: true})); }"
        " return {tryb_vat: !!t, stawka: !!s}; })()"
    )
    _zrzuty_kontrola.pola_formularza_obecne(pola)
    # Kadr pokazuje nagłówek, nabywcę i białą listę VAT z otwartym panelem.
    # Dół kadru leży na dolnej krawędzi ostatniego pola, które mieści się w limicie,
    # żeby żadne pole ani podpis nie został przecięty w połowie.
    przegladarka.js("(() => { document.querySelector('details.sekcja').open = true; window.scrollTo(0, 0); })()")
    wysokosc_kadru = int(przegladarka.js(f"({_JS_WYSOKOSC_KADRU})({MAKS_WYSOKOSC_KADRU})"))
    if wysokosc_kadru <= 0:
        raise RuntimeError("Brak pola mieszczącego się w kadrze wystawienia faktury.")
    przegladarka.ustaw_wysokosc(wysokosc_kadru)
    przegladarka.js("new Promise(r => setTimeout(r, 300))")
    zrzut("strona-04-wystawienie-faktury", wysokosc=wysokosc_kadru)

    # Pozycje są na dole formularza, więc nie da się ich przewinąć na górę
    # okna; zamiast tego okno dostaje wysokość od etykiety adresu sprzedawcy
    # do końca strony i jest przewinięte na sam dół.
    wysokosc_pozycji = przegladarka.js(
        "Math.ceil(document.documentElement.scrollHeight - window.scrollY"
        " - document.querySelector('label[for=sprzedawca_adres_l1]').getBoundingClientRect().top + 24)"
    )
    przegladarka.ustaw_wysokosc(int(wysokosc_pozycji))
    przegladarka.js("window.scrollTo(0, document.documentElement.scrollHeight)")
    przegladarka.js("new Promise(r => setTimeout(r, 300))")
    zrzut("strona-04b-wystawienie-faktury-pozycje")
    przegladarka.ustaw_wysokosc(WYSOKOSC)

    przegladarka.idz(f"{adres}/vat-jpk?okres={_zrzuty_dane.OKRES_PRZYKLADOWY}")
    zrzut("strona-05-vat-i-jpk")

    przegladarka.idz(f"{adres}/ksiega")
    zrzut("strona-06-kpir")

    przegladarka.idz(f"{adres}/centrum/ustawienia-firmy")
    zrzut("strona-07-ustawienia-firmy")
    return zapisane


def main() -> int:
    WYJSCIE.mkdir(parents=True, exist_ok=True)
    przegladarka: Przegladarka | None = None
    serwer: uvicorn.Server | None = None
    try:
        plik_config = _przygotuj_podmiot()
        cfg = core_config.wczytaj(sciezka_config=plik_config)
        ust = UstawieniaWeb(
            cfg=cfg,
            konta=ustawienia_kont(cfg),
            klucz_totp=secrets.token_bytes(32),
            klucz_sesji=secrets.token_bytes(32),
        )
        _zaloz_konto(ust)
        port = _wolny_port()
        serwer = _uruchom_serwer(ust, port)
        przegladarka = Przegladarka(PIASKOWNICA / "profil-chromium")
        zapisane = _zrzuty(przegladarka, f"http://127.0.0.1:{port}", cfg.firma_adres)
    finally:
        if przegladarka is not None:
            przegladarka.zamknij()
        if serwer is not None:
            serwer.should_exit = True
        shutil.rmtree(PIASKOWNICA, ignore_errors=True)
    print(f"\nZapisano {len(zapisane)} zrzutów w {WYJSCIE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
