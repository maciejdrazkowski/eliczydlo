"""Straże całej aplikacji i dostęp do baz w obrębie jednego żądania.

`straz_sesji` i `straz_csrf` są zależnościami CAŁEJ aplikacji
(`FastAPI(dependencies=…)`), więc każda nowa trasa jest chroniona bez
pamiętania o tym w trasie. Publiczne są wyłącznie `/logowanie`,
`/logowanie/…` i `/zdrowie`; `/static/…` i `/czcionki/…` to podmontowane pliki,
których zależności nie dotyczą. Test przechodzi po wszystkich
trasach `app.routes`, więc wyjątek dopisany tutaj albo trasa
podmontowana z pominięciem straży czerwieni bramkę.

Adres klienta: żądania przychodzą wyłącznie przez Caddy po gnieździe unix
(`/run/eliczydlo-sock/web.sock`, grupa `eliczydlo-sock`), a Caddy
nadpisuje `X-Real-IP` adresem połączenia (`header_up X-Real-IP
{remote_host}`). Strona ufa tylko temu nagłówkowi; `X-Forwarded-For`
podany przez klienta nie ma żadnego znaczenia.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request
from starlette.datastructures import FormData

from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.konta import magazyn
from eliczydlo.uslugi import rejestr_podmiotow
from eliczydlo.web.auth import logowanie, sesje
from eliczydlo.web.ustawienia import UstawieniaWeb

if TYPE_CHECKING:
    import sqlite3

NAGLOWEK_ADRESU = "x-real-ip"
_METODY_BEZPIECZNE = frozenset({"GET", "HEAD", "OPTIONS"})


class WymaganeLogowanie(Exception):
    """Brak ważnej sesji — obsługa w `aplikacja`: 303 na `/logowanie`."""


def publiczna(sciezka: str) -> bool:
    return sciezka in ("/logowanie", "/zdrowie") or sciezka.startswith("/logowanie/")


def ustawienia(request: Request) -> UstawieniaWeb:
    ust = request.app.state.ustawienia
    assert isinstance(ust, UstawieniaWeb)
    return ust


@contextmanager
def baza_kont(ust: UstawieniaWeb) -> Iterator[sqlite3.Connection]:
    conn = magazyn.otworz(ust.konta.baza_kont)
    try:
        yield conn
    finally:
        conn.close()


def cfg_podmiotu(ust: UstawieniaWeb, entity_id: str) -> Konfiguracja:
    """Config podmiotu z sesji: główny config strony albo wpis rejestru
    (`ELICZYDLO_REJESTR`). Podmiot spoza rejestru to odmowa.

    Główna firma czyta `config.toml` z dysku przy każdym żądaniu, bo zapis z ekranu ustawień zmienia ten plik
    i następna faktura ma już nowe dane. Konfiguracja w pamięci (bez pliku) zostaje jak była."""
    if entity_id == ust.cfg.firma_nip:
        if ust.cfg.sciezka_config is None:
            return ust.cfg
        cfg = core_config.wczytaj(sciezka_config=ust.cfg.plik_config)
        if cfg.firma_nip != entity_id:
            raise HTTPException(status_code=409, detail="Plik ustawień opisuje inną firmę. Uruchom program ponownie.")
        return cfg
    for wpis in rejestr_podmiotow.wczytaj():
        if wpis.entity_id == entity_id:
            cfg = core_config.wczytaj(sciezka_config=wpis.plik_config)
            if cfg.firma_nip != entity_id:
                break
            return cfg
    raise HTTPException(status_code=409, detail=f"Podmiotu {entity_id} nie ma w rejestrze strony.")


@contextmanager
def baza_podmiotu(ust: UstawieniaWeb, entity_id: str) -> Iterator[tuple[Konfiguracja, sqlite3.Connection]]:
    """Baza księgowa podmiotu sesji przez `klienci.sesja.otworz_baze` —
    jedno połączenie na żądanie, zamykane tutaj."""
    cfg = cfg_podmiotu(ust, entity_id)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="web", tryb_migracji="wedlug_configu")
    try:
        yield cfg, conn
    finally:
        conn.close()


def sesja_zalogowana(request: Request) -> magazyn.Sesja:
    sesja = getattr(request.state, "sesja", None)
    if not isinstance(sesja, magazyn.Sesja):
        raise WymaganeLogowanie()
    return sesja


def klient(request: Request) -> logowanie.Klient | None:
    """Klient z `X-Real-IP`; `None`, gdy nagłówka nie ma albo nie jest
    adresem IP (strona wtedy odmawia logowania zamiast zgadywać)."""
    adres = request.headers.get(NAGLOWEK_ADRESU, "")
    try:
        return logowanie.klient(adres)
    except ValueError:
        return None


def _odpytanie_zadania(request: Request) -> bool:
    return request.method == "GET" and request.url.path.startswith("/zadania/")


def straz_sesji(request: Request) -> None:
    """Każda trasa poza publicznymi wymaga ważnej, zalogowanej sesji
    (bezczynność 30 min, maks. 12 h — `auth.polityka`). Ważna sesja dostaje
    nowy czas aktywności i ląduje w `request.state.sesja`."""
    if publiczna(request.url.path):
        return
    ust = ustawienia(request)
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        sesja = sesje.wczytaj(conn, ust.klucz_sesji, request.cookies.get(sesje.CIASTKO_SESJI), teraz=teraz)
        if sesja is None or sesja.stan != "zalogowana":
            raise WymaganeLogowanie()
        # Odpytywanie stanu zadania (HTMX co 2 s) to nie aktywność właściciela:
        # bez tego wyjątku karta zostawiona z niedokończonym zadaniem trzymałaby
        # sesję do 12 h mimo limitu bezczynności.
        if not _odpytanie_zadania(request):
            magazyn.odnotuj_aktywnosc(conn, sesja.skrot_tokenu, teraz=teraz)
    request.state.sesja = sesja


#: Pola formularza spoza skrótu danych: `token_operacji` jest kluczem operacji, a `csrf` zmienia się z sesją.
_POLA_SPOZA_SKROTU = frozenset({sesje.POLE_CSRF, "token_operacji"})


async def _skrot_danych(request: Request, formularz: FormData) -> str:
    """SHA-256 danych POST: ścieżka żądania i pola w kolejności (nazwa i wartość, z powtórzeniami).
    Plik wchodzi nazwą i skrótem treści, a po czytaniu wraca na początek, żeby trasa mogła go odczytać.
    Ten sam skrót to te same dane wysłane na ten sam adres."""
    pozycje: list[list[str]] = []
    for nazwa, wartosc in formularz.multi_items():
        if nazwa in _POLA_SPOZA_SKROTU:
            continue
        if isinstance(wartosc, str):
            pozycje.append(["pole", nazwa, wartosc])
            continue
        skrot_pliku = hashlib.sha256()
        while blok := await wartosc.read(65536):
            skrot_pliku.update(blok)
        await wartosc.seek(0)
        pozycje.append(["plik", nazwa, wartosc.filename or "", skrot_pliku.hexdigest()])
    zapis = json.dumps([request.url.path, pozycje], ensure_ascii=False)
    return hashlib.sha256(zapis.encode("utf-8")).hexdigest()


async def straz_csrf(request: Request) -> None:
    """Każde żądanie zmieniające stan (POST i inne poza GET/HEAD/OPTIONS)
    niesie token CSRF w polu `csrf` albo nagłówku `X-CSRF-Token`.

    Trasy zalogowane porównują go z tokenem sesji; strony logowania (przed
    sesją) — z podpisanym ciasteczkiem `__Host-csrf`. Brak albo niezgodność
    to 403, zanim trasa cokolwiek zrobi.

    Po sprawdzeniu zostawia w `request.state.skrot_danych` skrót danych formularza
    (`_skrot_danych`). Trasy są synchroniczne, więc czytanie formularza dzieje się tu, a nie w trasie.
    Dla GET/HEAD/OPTIONS skrót jest pusty."""
    if request.method in _METODY_BEZPIECZNE:
        request.state.skrot_danych = ""
        return
    formularz = await request.form()
    podany = request.headers.get(sesje.NAGLOWEK_CSRF)
    if podany is None:
        wartosc = formularz.get(sesje.POLE_CSRF)
        podany = wartosc if isinstance(wartosc, str) else None
    if not podany:
        raise HTTPException(status_code=403, detail="Brak tokenu CSRF.")
    if publiczna(request.url.path):
        ciastko = request.cookies.get(sesje.CIASTKO_CSRF, "")
        poprawny = (
            bool(ciastko)
            and sesje.zgodne(ciastko, podany)
            and sesje.csrf_logowania_poprawny(ustawienia(request).klucz_sesji, podany)
        )
    else:
        sesja = sesja_zalogowana(request)
        poprawny = sesje.csrf_formularza_zgodny(podany, sesja.csrf, sesja.entity_id)
    if not poprawny:
        raise HTTPException(
            status_code=403,
            detail="Formularz jest z poprzedniej sesji. Nic nie zapisano. Skopiuj wpisane dane i odśwież stronę.",
        )
    request.state.skrot_danych = await _skrot_danych(request, formularz)
