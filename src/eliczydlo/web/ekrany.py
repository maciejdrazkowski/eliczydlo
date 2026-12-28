"""Szkielet ekranów strony: rejestr, menu, dostęp do bazy w żądaniu.

Kontrakt dodawania ekranów:

* ekran = moduł `web/trasy/<klucz>.py` z dwoma nazwami na poziomie
  modułu: `router` (`APIRouter`) i `EKRAN = Ekran(klucz=…, sciezka=…)`;
* `klucz` to nazwa pliku ekranu okna z tabeli `web/ekrany_gui.py` i
  jednocześnie nazwa modułu — rejestr sam znajduje moduł, więc
  dopisanie ekranu NIE dotyka `aplikacja.py` ani układu strony;
* etykieta, grupa, kolejność i tor pozycji menu pochodzą z tabeli
  `ekrany_gui`, nie z modułu (jedno źródło, zgodność z oknem pilnuje testów);
* tor (KPiR albo księgi handlowe) rozstrzyga wyłącznie
  `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)` (reguły 6 i 13):
  pozycja innego toru znika z menu (`menu_dla`), a trasa odpowiada 404
  (`otworz(request, EKRAN)`).

Moduły `logowanie`, `zadania` i `sesja` to infrastruktura strony (nie ekrany) i są
włączane w `aplikacja.py` jawnie.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.konta import magazyn
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import okres as uslugi_okres
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.web import ekrany_gui, trasy, uklad
from eliczydlo.web.auth import sesje
from eliczydlo.web.okres_miesiaca import nazwa_miesiaca, okres_ekranu
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.strony import SZABLONY
from eliczydlo.web.ustawienia import UstawieniaWeb
from eliczydlo.web.zaleznosci import baza_podmiotu, sesja_zalogowana, ustawienia

if TYPE_CHECKING:
    import sqlite3

MODULY_INFRASTRUKTURY = frozenset({"logowanie", "zadania", "sesja"})

# Domyślny limit treści żądania.
LIMIT_FORMULARZA = 1024 * 1024
#: Limity plików z założeń: wyciąg MT940 i załącznik roczny.
LIMIT_MT940 = 1024 * 1024
#: Wgrany plik JPK_V7M/UPO do czytelnego podglądu — plik za rok bywa
#: większy niż wyciąg bankowy (setki wierszy ewidencji).
LIMIT_PODGLAD_JPK = 8 * 1024 * 1024
LIMIT_ZALACZNIK_ROCZNY = 10 * 1024 * 1024

_ROK_MIN = 2000
_ROK_MAX = 2100
_OKRES_NAGLOWKA = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


@dataclass(frozen=True)
class Ekran:
    """Deklaracja ekranu w jego module (`EKRAN = Ekran`)."""

    #: Klucz z `ekrany_gui.EKRANY` = nazwa modułu `web/trasy/<klucz>.py`.
    klucz: str
    #: Adres pozycji menu (strona główna ekranu), np. `/ksiega`.
    sciezka: str
    #: Klucze elementów `ekrany_gui.ELEMENTY` (kreator, dialogi, akcje
    #: menu, powłoka), których odpowiednik jest na stronach tego ekranu.
    pokrywa: tuple[str, ...] = ()
    #: Limity plików (bajty) dla tras wgrywających: `{"/bank/mt940":
    #: LIMIT_MT940}`. Aplikacja liczy je do limitu treści żądania; reszta
    #: tras ma `LIMIT_FORMULARZA`.
    limity_wgrywania: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Zarejestrowany:
    ekran: Ekran
    router: APIRouter
    modul: str


def zaladuj() -> tuple[Zarejestrowany, ...]:
    """Znajduje moduły ekranów w `web/trasy/` i sprawdza ich kontrakt.

    Moduł bez `EKRAN`, który nie jest infrastrukturą, to błąd (a nie
    cicho pominięta trasa): ekran, który nie trafił do rejestru, nie
    miałby ani menu, ani sprawdzenia/."""
    wynik: list[Zarejestrowany] = []
    klucze_gui = {e.klucz for e in ekrany_gui.EKRANY}
    elementy = ekrany_gui.klucze_elementow()
    for info in sorted(pkgutil.iter_modules(trasy.__path__), key=lambda i: i.name):
        if info.name in MODULY_INFRASTRUKTURY:
            continue
        modul = importlib.import_module(f"{trasy.__name__}.{info.name}")
        ekran = getattr(modul, "EKRAN", None)
        router = getattr(modul, "router", None)
        if not isinstance(ekran, Ekran) or not isinstance(router, APIRouter):
            raise KonfiguracjaError(
                f"web/trasy/{info.name}.py nie deklaruje `EKRAN = Ekran(...)` i `router = APIRouter()` "
                "(moduł infrastruktury dopisuje się do `MODULY_INFRASTRUKTURY`).", kod="konfiguracja.rejestr_ekranow_strony"
            )
        if ekran.klucz != info.name:
            raise KonfiguracjaError(f"web/trasy/{info.name}.py: EKRAN.klucz={ekran.klucz!r}, oczekiwano {info.name!r}.", kod="konfiguracja.rejestr_ekranow_strony")
        if ekran.klucz not in klucze_gui:
            raise KonfiguracjaError(f"Ekranu {ekran.klucz!r} nie ma w tabeli web/ekrany_gui.py.", kod="konfiguracja.rejestr_ekranow_strony")
        if not ekran.sciezka.startswith("/"):
            raise KonfiguracjaError(f"{ekran.klucz}: sciezka {ekran.sciezka!r} musi zaczynać się od '/'.", kod="konfiguracja.rejestr_ekranow_strony")
        brak = [k for k in ekran.pokrywa if k not in elementy]
        if brak:
            raise KonfiguracjaError(f"{ekran.klucz}: `pokrywa` wskazuje nieznane elementy {brak}.", kod="konfiguracja.rejestr_ekranow_strony")
        for sciezka, limit in ekran.limity_wgrywania.items():
            if not sciezka.startswith("/") or limit <= 0:
                raise KonfiguracjaError(f"{ekran.klucz}: zły limit wgrywania {sciezka!r}={limit!r}.", kod="konfiguracja.rejestr_ekranow_strony")
        wynik.append(Zarejestrowany(ekran=ekran, router=router, modul=info.name))
    return tuple(wynik)


def limity_wgrywania(rejestr: tuple[Zarejestrowany, ...]) -> dict[str, int]:
    limity: dict[str, int] = {}
    for wpis in rejestr:
        for sciezka, limit in wpis.ekran.limity_wgrywania.items():
            if sciezka in limity:
                raise KonfiguracjaError(f"Limit wgrywania dla {sciezka!r} zadeklarowany dwa razy.", kod="konfiguracja.rejestr_ekranow_strony")
            limity[sciezka] = limit
    return limity


# --- menu ---------------------------------------------------------------


@dataclass(frozen=True)
class PozycjaMenu:
    etykieta: str
    sciezka: str
    aktywna: bool
    #: Klucz ekranu (`ekrany_gui`) i nazwa ikony z `static/ikony.svg`
    #: (`web/uklad.py`) — tylko do wyświetlenia menu i dolnego paska.
    klucz: str = ""
    ikona: str = ""


@dataclass(frozen=True)
class GrupaMenu:
    #: Pusty napis = pozycja najwyższego poziomu (bez nagłówka grupy).
    etykieta: str
    pozycje: tuple[PozycjaMenu, ...]


def dostepny(tor: str, cfg: Konfiguracja) -> bool:
    """Czy pozycja o danym torze istnieje dla podmiotu (jedyny predykat
    toru strony)."""
    if tor == ekrany_gui.TOR_OBA:
        return True
    if tor == ekrany_gui.TOR_JDG:
        return uslugi_kpir.placi_pit_osoby_fizycznej(cfg)
    if tor == ekrany_gui.TOR_SPOLKA_CYWILNA:
        return uslugi_spolka.jest_spolka_cywilna(cfg)
    handlowe = prowadzi_ksiegi_handlowe(cfg)
    return handlowe if tor == ekrany_gui.TOR_KSIEGI_HANDLOWE else not handlowe


def _aktywna(sciezka_pozycji: str, sciezka_biezaca: str) -> bool:
    if sciezka_pozycji == "/":
        return sciezka_biezaca == "/"
    return sciezka_biezaca == sciezka_pozycji or sciezka_biezaca.startswith(f"{sciezka_pozycji}/")


def menu_dla(cfg: Konfiguracja, sciezka_biezaca: str, rejestr: tuple[Zarejestrowany, ...]) -> tuple[GrupaMenu, ...]:
    """Menu podmiotu: tylko ekrany zarejestrowane na stronie i tylko tego
    toru księgowego, w kolejności okna."""
    zarejestrowane = {w.ekran.klucz: w.ekran for w in rejestr}
    grupy: list[GrupaMenu] = []
    for wpis in ekrany_gui.EKRANY:
        ekran = zarejestrowane.get(wpis.klucz)
        if ekran is None or not dostepny(wpis.tor, cfg):
            continue
        pozycja = PozycjaMenu(
            wpis.etykieta,
            ekran.sciezka,
            _aktywna(ekran.sciezka, sciezka_biezaca),
            klucz=wpis.klucz,
            ikona=uklad.ikona(wpis.klucz),
        )
        if wpis.grupa and grupy and grupy[-1].etykieta == wpis.grupa:
            grupy[-1] = GrupaMenu(wpis.grupa, (*grupy[-1].pozycje, pozycja))
        else:
            grupy.append(GrupaMenu(wpis.grupa, (pozycja,)))
    return tuple(grupy)


# --- dostęp w żądaniu -----------------------------------------------------


@dataclass(frozen=True)
class KontekstEkranu:
    """Wszystko, czego trasa ekranu potrzebuje w jednym żądaniu: config
    podmiotu sesji, połączenie z jego bazą (zamykane przez `otworz`),
    sesja i zegar strony."""

    cfg: Konfiguracja
    conn: sqlite3.Connection
    sesja: magazyn.Sesja
    ust: UstawieniaWeb
    teraz: datetime
    #: Miesiąc RRRR-MM z `?okres=` albo miesiąc startowy: ten sam dla nagłówka i każdego ekranu miesięcznego.
    okres: str
    #: Adres ekranu (`/bank`), pod którym strona się wyświetla; odsyłacze miesiąca idą pod nim.
    sciezka: str

    @property
    def csrf(self) -> str:
        return sesje.csrf_formularza(self.sesja.csrf, self.sesja.entity_id)

    @property
    def rok_biezacy(self) -> int:
        return self.teraz.year

    @property
    def rok_okresu(self) -> int:
        """Rok miesiąca z nagłówka: domyślny rok list i formularzy, nie rok zegara."""
        return int(self.okres[:4])

    def kontekst(self, powod: str) -> Kontekst:
        """Koperta polecenia do adaptera (`klienci.polecenia.*`)."""
        return sesja_bazy.nowy_kontekst(self.sesja.entity_id, zrodlo="web", powod=powod)


def rok_domyslny_ekranu(request: Request, kon: KontekstEkranu) -> int:
    """Rok, gdy zapytanie go nie niesie. GET pokazuje rok miesiąca z nagłówka. POST bierze rok z formularza,
    a pusty rok zostaje rokiem zegara jak dotąd, bo zapis nie może zmienić roku przez nagłówek."""
    return kon.rok_okresu if request.method == "GET" else kon.rok_biezacy


def sprawdz_tor(ekran: Ekran, cfg: Konfiguracja) -> None:
    wpis = ekrany_gui.ekran(ekran.klucz)
    if not dostepny(wpis.tor, cfg):
        raise HTTPException(status_code=404, detail="Tego ekranu nie ma dla księgi tego podmiotu.")


@contextmanager
def otworz(request: Request, ekran: Ekran | None = None) -> Iterator[KontekstEkranu]:
    """Baza podmiotu sesji na czas żądania. Z `ekran` sprawdza tor
    księgowy (404 dla ekranu drugiego toru)."""
    ust = ustawienia(request)
    sesja = sesja_zalogowana(request)
    with baza_podmiotu(ust, sesja.entity_id) as (cfg, conn):
        if ekran is not None:
            sprawdz_tor(ekran, cfg)
        teraz = ust.zegar().astimezone()
        yield KontekstEkranu(
            cfg=cfg,
            conn=conn,
            sesja=sesja,
            ust=ust,
            teraz=teraz,
            okres=okres_ekranu(request, teraz, cfg),
            sciezka=ekran.sciezka if ekran is not None else request.url.path,
        )


def sciezka_ekranu(request: Request, klucz: str, cfg: Konfiguracja) -> str | None:
    """Adres zarejestrowanego na stronie ekranu `klucz`, jeśli istnieje dla
    toru księgowego podmiotu; `None`, gdy ekranu jeszcze nie ma na stronie
    (kolejny etap) albo należy do drugiego toru. Do odnośników między
    ekranami (kroki pulpitu, cele skrzynki) — odnośnik do ekranu, którego
    nie ma, byłby przyciskiem, który nic nie robi."""
    wpis = ekrany_gui.ekran(klucz)
    if not dostepny(wpis.tor, cfg):
        return None
    for zarejestrowany in request.app.state.rejestr:
        if zarejestrowany.ekran.klucz == klucz:
            return str(zarejestrowany.ekran.sciezka)
    return None


#: Dane osoby, które stara podstrona czytała z adresu. Strzałka miesiąca ich nie przenosi, bo PESEL nie może
#: wracać w linkach ani w HTML strony.
_DANE_OSOBY_Z_ADRESU = frozenset({"dane_pesel"})


def _strzalka_miesiaca(request: Request, kon: KontekstEkranu, nowy: str) -> str:
    """Strzałka ‹ albo › wraca na tę samą podstronę (GET, z jej zapytaniem i nowym `okres`), a po zapisie (POST) na ekran."""
    if request.method == "GET":
        parametry = [
            (klucz, wartosc)
            for klucz, wartosc in request.query_params.multi_items()
            # `rok` też odpada: po zmianie miesiąca rok wynika z nowego okresu, a nie z poprzedniego adresu.
            if klucz not in ("okres", "rok", *_DANE_OSOBY_Z_ADRESU)
        ]
        return f"{request.url.path}?{urlencode([*parametry, ('okres', nowy)])}"
    return f"{kon.sciezka}?{urlencode({'okres': nowy})}"


def strona_ekranu(
    request: Request, kon: KontekstEkranu, szablon: str, kontekst: dict[str, Any], *, status: int = 200
) -> Response:
    """Pełna strona zalogowanego użytkownika z menu podmiotu (tor z
    `kon.cfg`), tokenem CSRF sesji i paskiem środowiska (NIP podmiotu i
    środowisko KSeF tej sesji; brak `[ksef] srodowisko_domyslne` to napis
    „nieustawione”, nie wartość zgadnięta)."""
    try:
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
    except HTTPException:
        srodowisko = ""
    menu = menu_dla(kon.cfg, request.url.path, request.app.state.rejestr)
    skroty, wiecej_aktywne = uklad.dolny_pasek(menu)
    # Miesiąc nagłówka: wskazany przez ekran (np. `okres` formularza po błędzie), a inaczej z `otworz`.
    okres = kontekst.get("okres")
    if not (isinstance(okres, str) and _OKRES_NAGLOWKA.fullmatch(okres)):
        okres = kon.okres
    return SZABLONY.TemplateResponse(
        request,
        szablon,
        {
            "csrf": kon.csrf,
            "zalogowany": True,
            "nawigacja": menu,
            "klucz_stopki_menu": uklad.KLUCZ_STOPKI,
            "dolny_pasek": skroty,
            "wiecej_aktywne": wiecej_aktywne,
            "pasek_srodowiska": {
                "nip": kon.cfg.firma_nip,
                "nazwa": str(kon.cfg.dane_surowe.get("firma", {}).get("nazwa", "")).strip(),
                "ksef": srodowisko,
            },
            **kontekst,
            # Klucze nagłówka idą po kontekście ekranu: nagłówek i odsyłacze mają jeden miesiąc, nawet gdy ekran nazywa swój okres tak samo.
            "okres_naglowka": okres,
            "okres_nazwa": nazwa_miesiaca(okres),
            "okres_wstecz": _strzalka_miesiaca(request, kon, uslugi_okres.sasiedni(okres, -1)),
            "okres_dalej": _strzalka_miesiaca(request, kon, uslugi_okres.sasiedni(okres, 1)),
        },
        status_code=status,
    )


# --- drobne wspólne reguły wejścia ----------------------------------------


def rok_z_napisu(tekst: str | None, domyslny: int) -> int:
    """Rok z zapytania (`?rok=`) albo pola formularza; brak = `domyslny`.
    Spoza czterocyfrowego zakresu to 400, nie zgadywanie."""
    if tekst is None or not tekst.strip():
        return domyslny
    tekst = tekst.strip()
    if not (len(tekst) == 4 and tekst.isdigit()) or not (_ROK_MIN <= int(tekst) <= _ROK_MAX):
        raise HTTPException(status_code=400, detail=f"Zły rok: {tekst!r}.")
    return int(tekst)


def lata_do_wyboru(rok_biezacy: int, wybrany: int) -> list[str]:
    """Lata do makra `wybor_roku`: cztery ostatnie i wybrany (gdy spoza
    nich), od najnowszego."""
    lata = {rok_biezacy - i for i in range(4)} | {wybrany}
    return [str(rok) for rok in sorted(lata, reverse=True)]


def sprawdz_potwierdzenie(wpisane: str, wymagane: str) -> None:
    """Pisemne potwierdzenie operacji nieodwracalnej: wpisany napis ma być
    DOKŁADNIE taki, jak wymagany przez trasę (np. `ZAMKNIJ 2026-09`).
    Frazę podaje trasa (z danych adaptera), nigdy formularz."""
    if wpisane.strip() != wymagane:
        raise HTTPException(status_code=400, detail="Potwierdzenie nie zgadza się z wymaganym napisem.")


@dataclass(frozen=True)
class Kolumna:
    """Kolumna wspólnej tabeli (`wspolne/makra.html: tabela`)."""

    klucz: str
    naglowek: str
    liczba: bool = False
