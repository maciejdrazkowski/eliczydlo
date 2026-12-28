"""Logowanie (hasło + drugi składnik), rejestracja drugiego składnika
jednorazowym linkiem z CLI i wylogowanie.

Trasy POST tego modułu nie wołają `klienci.polecenia` ani kolejki — to
uwierzytelnianie, nie operacje księgowe; każda jest imiennym wyjątkiem
reguły 14 (`_WEB_POST_BEZ_POLECENIA` w teście architektury) z powodem.

Stany sesji: `drugi_skladnik` (po haśle, 5 min na drugi składnik),
`rejestracja` (po linku i haśle, do 15 min, tylko dopisywanie składników)
i `zalogowana` (dostęp do strony). Przejście do `zalogowana` zakłada NOWĄ
sesję z nowym tokenem — token sprzed drugiego składnika ginie (ochrona
przed utrwaleniem sesji).
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Body, Form, Request
from fastapi.responses import JSONResponse, Response
from markupsafe import Markup

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.konta import magazyn
from eliczydlo.web.auth import kody, logowanie, passkey, polityka, sesje, totp
from eliczydlo.web.auth import konto as auth_konto
from eliczydlo.web.strony import przekieruj, strona_logowania, usun_ciastko, ustaw_ciastko
from eliczydlo.web.ustawienia import UstawieniaWeb
from eliczydlo.web.zaleznosci import baza_kont, klient, sesja_zalogowana, ustawienia

if TYPE_CHECKING:
    import sqlite3

router = APIRouter()

_BRAK_ADRESU = "Brak adresu klienta (X-Real-IP). Strona przyjmuje logowanie wyłącznie przez Caddy."
_SESJA_WYGASLA = "Sesja logowania wygasła albo jej nie ma. Zaloguj się od nowa."


def _godzina(chwila: datetime) -> str:
    return chwila.astimezone().strftime("%H:%M")


def _sesja(
    request: Request, conn: sqlite3.Connection, ust: UstawieniaWeb, stan: magazyn.StanSesji
) -> magazyn.Sesja | None:
    s = sesje.wczytaj(conn, ust.klucz_sesji, request.cookies.get(sesje.CIASTKO_SESJI), teraz=ust.zegar())
    return s if s is not None and s.stan == stan else None


def _ustaw_sesje(odpowiedz: Response, nowa: sesje.NowaSesja, teraz: datetime) -> Response:
    ustaw_ciastko(
        odpowiedz,
        sesje.CIASTKO_SESJI,
        nowa.token,
        max_age=max(1, math.ceil((nowa.wygasa - teraz).total_seconds())),
    )
    return odpowiedz


def _bez_adresu(request: Request, ust: UstawieniaWeb, szablon: str, kontekst: dict[str, Any]) -> Response:
    """Każda próba zostawia ślad — także ta bez adresu klienta."""
    with baza_kont(ust) as conn:
        magazyn.zapisz_logowanie(
            conn,
            teraz=ust.zegar(),
            login=str(kontekst.get("login", "")),
            adres="",
            klucz_adresu="",
            etap="haslo",
            wynik="odmowa",
            powod="brak_adresu_klienta",
        )
    return strona_logowania(request, ust, szablon, {**kontekst, "blad": _BRAK_ADRESU}, status=400)


def _odmowa_hasla(
    request: Request,
    ust: UstawieniaWeb,
    szablon: str,
    kontekst: dict[str, Any],
    wynik: logowanie.WynikHasla,
    teraz: datetime,
) -> Response:
    if wynik.rodzaj == "dlawienie":
        assert wynik.do is not None
        sekundy = max(1, math.ceil((wynik.do - teraz).total_seconds()))
        odpowiedz = strona_logowania(
            request,
            ust,
            szablon,
            {**kontekst, "blad": f"Za dużo błędnych haseł z tego adresu. Spróbuj za {sekundy} s."},
            status=429,
        )
        odpowiedz.headers["Retry-After"] = str(sekundy)
        return odpowiedz
    if wynik.rodzaj == "blokada":
        assert wynik.do is not None
        return strona_logowania(
            request,
            ust,
            szablon,
            {
                **kontekst,
                "blad": f"Konto zablokowane do {_godzina(wynik.do)} po błędnych drugich składnikach. "
                "Odblokowanie wcześniej: `eliczydlo web konto-odblokuj` na serwerze.",
            },
            status=423,
        )
    if wynik.rodzaj == "brak_drugiego":
        return strona_logowania(
            request,
            ust,
            szablon,
            {
                **kontekst,
                "blad": "Konto nie ma drugiego składnika. Zarejestruj go linkiem z "
                "`eliczydlo web konto-zaloz` albo `konto-resetuj-2fa`.",
            },
            status=403,
        )
    return strona_logowania(
        request, ust, szablon, {**kontekst, "blad": "Zły login albo hasło."}, status=401
    )


# --- hasło -------------------------------------------------------------------


@router.get("/logowanie")
def strona_hasla(request: Request) -> Response:
    return strona_logowania(request, ustawienia(request), "logowanie.html", {})


@router.post("/logowanie")
def zaloguj_haslem(request: Request, login: str = Form(""), haslo: str = Form("")) -> Response:
    ust = ustawienia(request)
    login = login.strip()
    k = klient(request)
    if k is None:
        return _bez_adresu(request, ust, "logowanie.html", {"login": login})
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        # Porzucone sesje (np. po haśle bez drugiego składnika) nie rosną w nieskończoność.
        magazyn.usun_wygasle_sesje(conn, teraz=teraz)
        wynik = logowanie.sprawdz_haslo(conn, login=login, haslo=haslo, k=k, teraz=teraz)
        if wynik.rodzaj != "dalej":
            return _odmowa_hasla(request, ust, "logowanie.html", {"login": login}, wynik, teraz)
        assert wynik.konto_id is not None
        nowa = sesje.zaloz(
            conn,
            ust.klucz_sesji,
            konto_id=wynik.konto_id,
            stan="drugi_skladnik",
            entity_id=ust.cfg.firma_nip,
            teraz=teraz,
            wygasa=teraz + polityka.CZAS_NA_DRUGI_SKLADNIK,
        )
    return _ustaw_sesje(przekieruj("/logowanie/drugi-skladnik"), nowa, teraz)


# --- drugi składnik -------------------------------------------------------------


def _po_drugim(
    request: Request,
    conn: sqlite3.Connection,
    ust: UstawieniaWeb,
    s: magazyn.Sesja,
    wynik: logowanie.WynikDrugiego,
    teraz: datetime,
    *,
    json: bool,
) -> Response:
    if wynik.rodzaj == "sukces":
        magazyn.usun_sesje(conn, s.skrot_tokenu)
        nowa = sesje.zaloz(
            conn,
            ust.klucz_sesji,
            konto_id=s.konto_id,
            stan="zalogowana",
            entity_id=s.entity_id,
            teraz=teraz,
            wygasa=teraz + polityka.SESJA_MAKS,
        )
        odpowiedz: Response = JSONResponse({"przekieruj": "/"}) if json else przekieruj("/")
        return _ustaw_sesje(odpowiedz, nowa, teraz)
    if wynik.rodzaj == "blokada":
        assert wynik.do is not None
        komunikat = (
            f"Konto zablokowane do {_godzina(wynik.do)} po {polityka.BLEDY_DRUGIEGO_DO_BLOKADY} "
            "błędnych drugich składnikach. Odblokowanie wcześniej: `eliczydlo web konto-odblokuj`."
        )
        odpowiedz = (
            JSONResponse({"blad": komunikat}, status_code=423)
            if json
            else strona_logowania(request, ust, "logowanie.html", {"blad": komunikat}, status=423)
        )
        usun_ciastko(odpowiedz, sesje.CIASTKO_SESJI)
        return odpowiedz
    if wynik.rodzaj == "wstrzymane":
        komunikat = (
            "Limit prób drugiego składnika zajęły trwające żądania. Spróbuj ponownie za chwilę. "
            "Jeśli ten komunikat nie znika: `eliczydlo web konto-odblokuj` na serwerze."
        )
        if json:
            return JSONResponse({"blad": komunikat}, status_code=429)
        return _strona_drugiego(request, conn, ust, s, blad=komunikat, status=429)
    komunikat = f"Zły drugi składnik. Do blokady konta zostało prób: {wynik.pozostalo}."
    if json:
        return JSONResponse({"blad": komunikat}, status_code=401)
    return _strona_drugiego(request, conn, ust, s, blad=komunikat, status=401)


def _strona_drugiego(
    request: Request,
    conn: sqlite3.Connection,
    ust: UstawieniaWeb,
    s: magazyn.Sesja,
    *,
    blad: str = "",
    status: int = 200,
) -> Response:
    ma_passkey = any(sk.rodzaj == "webauthn" for sk in magazyn.drugie_skladniki(conn, s.konto_id))
    return strona_logowania(
        request, ust, "drugi_skladnik.html", {"ma_passkey": ma_passkey, "blad": blad}, status=status
    )


@router.get("/logowanie/drugi-skladnik")
def strona_drugiego(request: Request) -> Response:
    ust = ustawienia(request)
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "drugi_skladnik")
        if s is None:
            return przekieruj("/logowanie")
        return _strona_drugiego(request, conn, ust, s)


@router.post("/logowanie/drugi-skladnik")
def zaloguj_kodem(request: Request, kod: str = Form("")) -> Response:
    ust = ustawienia(request)
    k = klient(request)
    if k is None:
        return _bez_adresu(request, ust, "logowanie.html", {})
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "drugi_skladnik")
        if s is None:
            return strona_logowania(request, ust, "logowanie.html", {"blad": _SESJA_WYGASLA}, status=401)
        wynik = logowanie.drugi_skladnik_kod(
            conn, ust.klucz_totp, konto_id=s.konto_id, kod=kod, k=k, teraz=teraz
        )
        return _po_drugim(request, conn, ust, s, wynik, teraz, json=False)


@router.post("/logowanie/passkey/opcje")
def opcje_passkey(request: Request) -> Response:
    ust = ustawienia(request)
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "drugi_skladnik")
        if s is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        skladniki = [sk.dane for sk in magazyn.drugie_skladniki(conn, s.konto_id) if sk.rodzaj == "webauthn"]
        if not skladniki:
            return JSONResponse({"blad": "Konto nie ma zarejestrowanego passkey."}, status_code=409)
        opcje, wyzwanie = passkey.opcje_logowania(rp_id=ust.konta.rp_id, skladniki=skladniki)
        magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, {**s.dane, "wyzwanie": wyzwanie})
    return JSONResponse(opcje)


@router.post("/logowanie/passkey")
def zaloguj_passkey(request: Request, odpowiedz: dict[str, Any] = Body(...)) -> Response:
    ust = ustawienia(request)
    k = klient(request)
    if k is None:
        return JSONResponse({"blad": _BRAK_ADRESU}, status_code=400)
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "drugi_skladnik")
        if s is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        wyzwanie = s.dane.get("wyzwanie")
        if not isinstance(wyzwanie, str):
            return JSONResponse({"blad": "Najpierw pobierz opcje passkey."}, status_code=400)
        # Wyzwanie jest jednorazowe: znika przed weryfikacją, także nieudaną.
        magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, {kl: w for kl, w in s.dane.items() if kl != "wyzwanie"})
        wynik = logowanie.drugi_skladnik_passkey(
            conn,
            konto_id=s.konto_id,
            odpowiedz=odpowiedz,
            wyzwanie=wyzwanie,
            rp_id=ust.konta.rp_id,
            origin=ust.konta.origin,
            k=k,
            teraz=teraz,
        )
        return _po_drugim(request, conn, ust, s, wynik, teraz, json=True)


# --- rejestracja drugiego składnika jednorazowym linkiem ------------------


@router.get("/logowanie/link/{token}")
def strona_linku(request: Request, token: str) -> Response:
    ust = ustawienia(request)
    with baza_kont(ust) as conn:
        wazny = magazyn.link_rejestracji_wazny(conn, auth_konto.skrot_linku(token), teraz=ust.zegar())
    if not wazny:
        return strona_logowania(request, ust, "link_niewazny.html", {}, status=404)
    return strona_logowania(request, ust, "link.html", {"token": token})


@router.post("/logowanie/link/{token}")
def uzyj_linku(request: Request, token: str, login: str = Form(""), haslo: str = Form("")) -> Response:
    ust = ustawienia(request)
    login = login.strip()
    kontekst = {"token": token, "login": login}
    k = klient(request)
    if k is None:
        return _bez_adresu(request, ust, "link.html", kontekst)
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        wynik = logowanie.sprawdz_haslo(
            conn, login=login, haslo=haslo, k=k, teraz=teraz, etap="rejestracja", wymagaj_drugiego=False
        )
        if wynik.rodzaj != "dalej":
            return _odmowa_hasla(request, ust, "link.html", kontekst, wynik, teraz)
        assert wynik.konto_id is not None
        if not magazyn.zuzyj_link_rejestracji(conn, auth_konto.skrot_linku(token), wynik.konto_id, teraz=teraz):
            logowanie.odnotuj_rejestracje(conn, login=login, k=k, powod="link_niewazny", teraz=teraz, udana=False)
            return strona_logowania(request, ust, "link_niewazny.html", {}, status=404)
        logowanie.odnotuj_rejestracje(conn, login=login, k=k, powod="link_uzyty", teraz=teraz, udana=True)
        nowa = sesje.zaloz(
            conn,
            ust.klucz_sesji,
            konto_id=wynik.konto_id,
            stan="rejestracja",
            entity_id=ust.cfg.firma_nip,
            teraz=teraz,
            wygasa=teraz + polityka.WAZNOSC_LINKU_REJESTRACJI,
        )
    return _ustaw_sesje(przekieruj("/logowanie/rejestracja"), nowa, teraz)


def _kody_jesli_brak(conn: sqlite3.Connection, konto_id: int, dane: dict[str, Any]) -> None:
    """Pierwszy zarejestrowany składnik dostaje komplet kodów zapasowych;
    jawne kody czekają w sesji do jednego pokazania (`strona_rejestracji`)."""
    if magazyn.niezuzyte_kody_zapasowe(conn, konto_id):
        return
    nowe = kody.nowe_kody()
    magazyn.zapisz_kody_zapasowe(conn, konto_id, kody.skroty(nowe))
    dane["kody"] = nowe


@router.get("/logowanie/rejestracja")
def strona_rejestracji(request: Request) -> Response:
    ust = ustawienia(request)
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "rejestracja")
        if s is None:
            return przekieruj("/logowanie")
        konto = magazyn.konto_po_id(conn, s.konto_id)
        assert konto is not None
        dane = dict(s.dane)
        kody_do_pokazania = dane.pop("kody", None)
        if "totp" not in dane:
            sekret = totp.nowy_sekret()
            dane["totp"] = totp.zaszyfruj(ust.klucz_totp, konto.id, sekret)
        else:
            sekret = totp.odszyfruj(ust.klucz_totp, konto.id, dane["totp"])
        if dane != s.dane:
            magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, dane)
        skladniki = magazyn.drugie_skladniki(conn, konto.id)
    uri = totp.uri(sekret, konto.login)
    return strona_logowania(
        request,
        ust,
        "rejestracja.html",
        {
            "kody": kody_do_pokazania,
            "uri": uri,
            "qr": Markup(totp.kod_qr_svg(uri)),
            "sekret": sekret,
            "liczba_totp": str(sum(1 for sk in skladniki if sk.rodzaj == "totp")),
            "liczba_passkey": str(sum(1 for sk in skladniki if sk.rodzaj == "webauthn")),
            "blad": request.query_params.get("blad", "") and "Zły kod z aplikacji — spróbuj jeszcze raz.",
        },
    )


@router.post("/logowanie/rejestracja/totp")
def zarejestruj_totp(request: Request, kod: str = Form("")) -> Response:
    ust = ustawienia(request)
    k = klient(request)
    if k is None:
        return _bez_adresu(request, ust, "logowanie.html", {})
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "rejestracja")
        if s is None:
            return przekieruj("/logowanie")
        konto = magazyn.konto_po_id(conn, s.konto_id)
        assert konto is not None
        oczekujacy = s.dane.get("totp")
        if not isinstance(oczekujacy, dict):
            return przekieruj("/logowanie/rejestracja")
        sekret = totp.odszyfruj(ust.klucz_totp, konto.id, oczekujacy)
        krok = totp.krok(sekret, kod, teraz, ostatni_krok=0)
        if krok is None:
            logowanie.odnotuj_rejestracje(conn, login=konto.login, k=k, powod="totp_zly_kod", teraz=teraz, udana=False)
            return przekieruj("/logowanie/rejestracja?blad=1")
        with magazyn.jednostka(conn):
            magazyn.dodaj_drugi_skladnik(conn, konto.id, "totp", {**oczekujacy, "ostatni_krok": krok}, teraz=teraz)
            dane = {kl: w for kl, w in s.dane.items() if kl != "totp"}
            _kody_jesli_brak(conn, konto.id, dane)
            magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, dane)
            logowanie.odnotuj_rejestracje(conn, login=konto.login, k=k, powod="totp", teraz=teraz, udana=True)
    return przekieruj("/logowanie/rejestracja")


@router.post("/logowanie/rejestracja/passkey/opcje")
def opcje_rejestracji_passkey(request: Request) -> Response:
    ust = ustawienia(request)
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "rejestracja")
        if s is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        konto = magazyn.konto_po_id(conn, s.konto_id)
        assert konto is not None
        istniejace = [sk.dane for sk in magazyn.drugie_skladniki(conn, konto.id) if sk.rodzaj == "webauthn"]
        opcje, wyzwanie = passkey.opcje_rejestracji(
            rp_id=ust.konta.rp_id, login=konto.login, konto_id=konto.id, istniejace=istniejace
        )
        magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, {**s.dane, "wyzwanie": wyzwanie})
    return JSONResponse(opcje)


@router.post("/logowanie/rejestracja/passkey")
def zarejestruj_passkey(request: Request, odpowiedz: dict[str, Any] = Body(...)) -> Response:
    ust = ustawienia(request)
    k = klient(request)
    if k is None:
        return JSONResponse({"blad": _BRAK_ADRESU}, status_code=400)
    teraz = ust.zegar()
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "rejestracja")
        if s is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        konto = magazyn.konto_po_id(conn, s.konto_id)
        assert konto is not None
        wyzwanie = s.dane.get("wyzwanie")
        dane = {kl: w for kl, w in s.dane.items() if kl != "wyzwanie"}
        magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, dane)
        if not isinstance(wyzwanie, str):
            return JSONResponse({"blad": "Najpierw pobierz opcje passkey."}, status_code=400)
        try:
            skladnik = passkey.zweryfikuj_rejestracje(
                odpowiedz, wyzwanie=wyzwanie, rp_id=ust.konta.rp_id, origin=ust.konta.origin
            )
        except NieprawidloweDaneError as blad:
            logowanie.odnotuj_rejestracje(conn, login=konto.login, k=k, powod="passkey_odrzucony", teraz=teraz, udana=False)
            return JSONResponse({"blad": str(blad)}, status_code=400)
        with magazyn.jednostka(conn):
            magazyn.dodaj_drugi_skladnik(conn, konto.id, "webauthn", skladnik, teraz=teraz)
            _kody_jesli_brak(conn, konto.id, dane)
            magazyn.zmien_dane_sesji(conn, s.skrot_tokenu, dane)
            logowanie.odnotuj_rejestracje(conn, login=konto.login, k=k, powod="passkey", teraz=teraz, udana=True)
    return JSONResponse({"przekieruj": "/logowanie/rejestracja"})


@router.post("/logowanie/rejestracja/koniec")
def zakoncz_rejestracje(request: Request) -> Response:
    ust = ustawienia(request)
    with baza_kont(ust) as conn:
        s = _sesja(request, conn, ust, "rejestracja")
        if s is not None:
            magazyn.usun_sesje(conn, s.skrot_tokenu)
    odpowiedz = przekieruj("/logowanie")
    usun_ciastko(odpowiedz, sesje.CIASTKO_SESJI)
    return odpowiedz


# --- wylogowanie (trasa chroniona: poza /logowanie) -----------------------


@router.post("/wyloguj")
def wyloguj(request: Request) -> Response:
    """Usuwa sesję z `web.db`: zachowane ciasteczko przestaje działać."""
    ust = ustawienia(request)
    s = sesja_zalogowana(request)
    k = klient(request) or logowanie.Klient(adres="", klucz="")
    with baza_kont(ust) as conn:
        magazyn.usun_sesje(conn, s.skrot_tokenu)
        konto = magazyn.konto_po_id(conn, s.konto_id)
        logowanie.odnotuj_wylogowanie(
            conn, login=konto.login if konto else "", k=k, teraz=ust.zegar()
        )
    odpowiedz = przekieruj("/logowanie")
    usun_ciastko(odpowiedz, sesje.CIASTKO_SESJI)
    return odpowiedz
