"""Straże strony: sesja, token CSRF i nagłówek Host przed każdą trasą.

Straże są zależnościami całej aplikacji, więc nowa trasa jest chroniona bez pamiętania o tym.
Sesje trzyma `app.state.sesje` pod kluczem z ciasteczka; wpisuje je logowanie.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from fastapi import Request

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import sesje as sesje_logowania
from eliczydlo.strona.logowanie.sesje import nowy_csrf
from eliczydlo.strona.logowanie.ustawienia import otwarta_baza, ustawienia as ustawienia_logowania
from eliczydlo.strona.ustawienia import Tryb, ustawienia_z_zadania

_BEZPIECZNE = frozenset({"GET", "HEAD", "OPTIONS"})
# Zamknięta lista POST przed zalogowaniem. Ich token CSRF jest podpisany i związany z ciasteczkiem `__Host-csrf`,
# bo sesji zalogowanej jeszcze nie ma. Nowa trasa logowania spoza tej listy dostaje zwykłą kontrolę.
_POST_PRZED_ZALOGOWANIEM = re.compile(
    r"/logowanie(?:/drugi-skladnik|/kod-zapasowy|/passkey(?:/opcje)?|/link/[A-Za-z0-9_-]+"
    r"|/rejestracja/(?:totp|passkey(?:/opcje)?|kody/plik|koniec))?"
)


class WymaganeLogowanie(Exception):
    """Brak sesji przy zwykłym żądaniu: aplikacja odsyła na logowanie."""


@dataclass(frozen=True, slots=True)
class Tozsamosc:
    osoba: str
    firma_id: str
    csrf: str


def publiczna(sciezka: str) -> bool:
    return sciezka in ("/start", "/zdrowie") or sciezka == "/logowanie" or sciezka.startswith("/logowanie/")


def nazwa_ciastka(tryb: Tryb) -> str:
    # Na serwerze prefiks __Host- wiąże ciasteczko z jednym adresem, bez domeny i ścieżki
    return "__Host-sesja" if tryb is Tryb.SERWER else "eliczydlo_lokalna"


def _sesje(request: Request) -> Mapping[str, Tozsamosc]:
    sesje: object = request.app.state.sesje
    if not isinstance(sesje, Mapping):
        raise ValueError("Aplikacja bez magazynu sesji: fabryka nie utworzyła app.state.sesje")
    return sesje


def _tozsamosc_lub_brak(request: Request) -> Tozsamosc | None:
    tozsamosc_zadania: object = getattr(request.state, "tozsamosc", None)
    return tozsamosc_zadania if isinstance(tozsamosc_zadania, Tozsamosc) else None


def tozsamosc(request: Request) -> Tozsamosc:
    wynik = _tozsamosc_lub_brak(request)
    if wynik is None:
        raise ValueError("Trasa czyta tożsamość bez straży sesji")
    return wynik


def csrf_tokenu(request: Request) -> str:
    wynik = _tozsamosc_lub_brak(request)
    return "" if wynik is None else wynik.csrf


def _sesja_wygasla() -> Odmowa:
    return Odmowa(
        kod="strona.sesja_wygasla",
        komunikat="Sesja wygasła. Nic nie zapisano.",
        co_dalej="Zaloguj się w nowej karcie i wyślij formularz jeszcze raz.",
    )


def _zly_host() -> Odmowa:
    return Odmowa(
        kod="strona.zly_host",
        komunikat="Adres w przeglądarce nie jest adresem tego programu.",
        co_dalej="Otwórz program ponownie i skorzystaj z jego okna.",
    )


def _zly_csrf() -> Odmowa:
    return Odmowa(
        kod="strona.zly_csrf",
        komunikat="Formularz jest z poprzedniej sesji. Nic nie zapisano.",
        co_dalej="Skopiuj wpisane dane i odśwież stronę.",
    )


def straz_hosta(request: Request) -> None:
    ust = ustawienia_z_zadania(request)
    # Obca nazwa w Host to próba podszycia przez DNS, więc odmowa zanim trasa cokolwiek zrobi
    if request.headers.get("host") != urlsplit(ust.origin).netloc:
        raise _zly_host()


def straz_sesji(request: Request) -> None:
    if publiczna(request.url.path):
        return
    ust = ustawienia_z_zadania(request)
    klucz = request.cookies.get(nazwa_ciastka(ust.tryb), "")
    wynik = _sesje(request).get(klucz) if klucz else None
    if wynik is None:
        # Żądanie HTMX dostaje 401 i zostawia formularz na ekranie; zwykłe żądanie idzie na logowanie
        if request.headers.get("HX-Request") == "true":
            raise _sesja_wygasla()
        raise WymaganeLogowanie()
    request.state.tozsamosc = wynik


def straz_origin(request: Request) -> None:
    # Przeglądarka podaje `Origin` przy zapisie, więc obca strona odpada zanim sprawdzi się sesję i token
    if request.method in _BEZPIECZNE:
        return
    pochodzenie = request.headers.get("origin")
    if pochodzenie is not None and pochodzenie != ustawienia_z_zadania(request).origin:
        raise _zly_csrf()


def zmien_firme(request: Request, firma_id: str) -> None:
    # Ta sama firma nie zmienia tokenu, więc formularz otwarty przed wyborem firmy nadal przechodzi
    wynik = _tozsamosc_lub_brak(request)
    if wynik is not None and wynik.firma_id == firma_id:
        return
    # Nowy token CSRF wiąże formularz z firmą: formularz z poprzedniej firmy przestaje przechodzić.
    magazyn: object = request.app.state.sesje
    if isinstance(magazyn, dict):
        # Lokalna sesja w pamięci: token zmienia się w słowniku, bo nie ma bazy kont
        klucz = request.cookies.get(nazwa_ciastka(ustawienia_z_zadania(request).tryb), "")
        magazyn[klucz] = replace(tozsamosc(request), firma_id=firma_id, csrf=nowy_csrf())
        return
    # Serwer: magazyn sesji jest tylko do odczytu, więc firmę i token zapisuje baza kont
    ust = ustawienia_logowania(request)
    token = request.cookies.get(sesje_logowania.CIASTKO_SESJI, "")
    with otwarta_baza(ust) as conn:
        sesje_logowania.ustaw_firme(conn, ust.klucz_sesji, token, firma_id)


async def straz_csrf(request: Request) -> None:
    if request.method in _BEZPIECZNE:
        return
    formularz = await request.form()
    podany = formularz.get("csrf")
    if _POST_PRZED_ZALOGOWANIEM.fullmatch(request.url.path):
        ust = ustawienia_logowania(request)
        ciastko = request.cookies.get(sesje_logowania.CIASTKO_CSRF, "")
        if not isinstance(podany, str) or not sesje_logowania.csrf_formularza_poprawny(ust.klucz_sesji, ciastko, podany):
            raise _zly_csrf()
        return
    wynik = _tozsamosc_lub_brak(request)
    if wynik is None or not isinstance(podany, str) or not podany:
        raise _zly_csrf()
    if not hmac.compare_digest(podany.encode("utf-8"), wynik.csrf.encode("utf-8")):
        raise _zly_csrf()
