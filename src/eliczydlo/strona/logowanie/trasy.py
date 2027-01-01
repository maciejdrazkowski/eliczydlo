"""Trasy logowania: hasło, drugi składnik (TOTP, kod zapasowy, passkey), rejestracja składników
jednorazowym linkiem, sesja i wylogowanie.

Sesje trzyma baza kont (`sesje.py`). Straże czytają je przez `MagazynSesji`, który przy każdym
żądaniu sprawdza wygaśnięcie. Czytanie nie zapisuje: wygasła sesja daje 401 albo 303 i nic się
nie zmienia w bazie.

Stany sesji: `drugi_skladnik` (po haśle, 5 min na drugi składnik), `rejestracja` (po linku i haśle,
do 15 min, tylko dopisywanie składników) i `zalogowana` (dostęp do strony).
Przejście do `zalogowana` zakłada nową sesję z nowym tokenem, więc token sprzed drugiego składnika
przestaje działać.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from markupsafe import Markup
from webauthn.helpers import base64url_to_bytes, decode_credential_public_key
from webauthn.helpers.exceptions import WebAuthnException

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.firmy import firmy as wpisy_firm
from eliczydlo.strona.logowanie import kody, logowanie, passkey, polityka, rejestracja, sesje, totp
from eliczydlo.strona.logowanie import konto as konto_logowania
from eliczydlo.strona.logowanie.ustawienia import (
    UstawieniaLogowania,
    czytaj_ustawienia,
    otwarta_baza,
    ustawienia,
)
from eliczydlo.strona.odmowy import status_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import Tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony, ustawienia_z_zadania
from eliczydlo.strona.widok import Czynnosc, Komunikat, RodzajCzynnosci, Ton

_SESJA_WYGASLA = "Sesja logowania wygasła albo jej nie ma. Zaloguj się od nowa."
_BRAK_ADRESU = "Brak adresu klienta (X-Real-IP). Strona przyjmuje logowanie wyłącznie przez Caddy."
_PO_ZALOGOWANIU = "/firmy"
_ADRES_KODOW = "/logowanie/rejestracja/kody/plik"
_PASSKEY_USZKODZONY = "Klucz passkey zapisany w programie jest uszkodzony. Zaloguj się kodem z aplikacji albo kodem zapasowym."
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EkranLogowania:
    """Dane szablonów logowania. `kody` wypełnia się tylko raz, po zapisaniu składnika."""

    komunikat: Komunikat | None = None
    login: str = ""
    link: str = ""
    qr: str = ""
    sekret: str = ""
    kody: tuple[str, ...] = ()
    kody_czynnosci: tuple[Czynnosc, ...] = ()
    ma_passkey: bool = False


class MagazynSesji(Mapping[str, Tozsamosc]):
    """Magazyn, który straże czytają jak słownik. Wpis to ważna sesja zalogowana w bazie kont.

    Wygasła albo bezczynna sesja daje brak wpisu, więc straż odpowiada 401 albo 303. Token CSRF jest
    od chwili założenia sesji, także przed wyborem firmy."""

    def __init__(self, ust: UstawieniaLogowania) -> None:
        self._ust = ust

    def __getitem__(self, klucz: str) -> Tozsamosc:
        with otwarta_baza(self._ust) as conn:
            sesja, _ = sesje.znajdz(
                conn, self._ust.klucz_sesji, klucz, teraz=self._ust.zegar.teraz(), stan="zalogowana"
            )
            if sesja is None:
                raise KeyError(klucz)
            konto = konta.konto_po_id(conn, sesja.konto_id)
        if konto is None:
            raise KeyError(klucz)
        return Tozsamosc(
            osoba=konto.login,
            firma_id=sesja.entity_id,
            csrf=sesja.csrf,
        )

    def __iter__(self) -> Iterator[str]:
        # Sesje siedzą w bazie i straże czytają je po kluczu, więc wyliczanie nie jest potrzebne
        return iter(())

    def __len__(self) -> int:
        return 0


# --- pomocnicze ------------------------------------------------------------------


def _blad(co_sie_stalo: str, co_dalej: str) -> Komunikat:
    return Komunikat(ton=Ton.BLAD, co_sie_stalo=co_sie_stalo, co_dalej=co_dalej)


def _blokada_konta() -> Komunikat:
    # Ten sam komunikat wraca z hasła i z drugiego składnika, więc tekst i polecenie są w jednym miejscu
    return _blad(
        "Konto jest zablokowane po błędnych drugich składnikach.",
        "Poczekaj na koniec blokady albo poproś administratora o odblokowanie: `eliczydlo strona konto-odblokuj LOGIN --config PLIK`.",
    )


def _ciastko_bezpieczne(odpowiedz: Response, nazwa: str, wartosc: str, max_age: int | None = None) -> None:
    # `__Host-` wymaga Secure, ścieżki `/` i braku domeny
    odpowiedz.set_cookie(
        nazwa,
        wartosc,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def _ustaw_sesje(odpowiedz: Response, token: str, czas: timedelta) -> None:
    _ciastko_bezpieczne(odpowiedz, sesje.CIASTKO_SESJI, token, max_age=max(1, int(czas.total_seconds())))


def _usun_ciastko_sesji(odpowiedz: Response) -> None:
    odpowiedz.delete_cookie(sesje.CIASTKO_SESJI, path="/", secure=True, httponly=True, samesite="strict")


def _token(request: Request) -> str:
    return request.cookies.get(sesje.CIASTKO_SESJI, "")


def _skrot(ust: UstawieniaLogowania, token: str) -> str:
    return sesje.skrot_tokenu(ust.klucz_sesji, token)


def _sesja_etapu(
    conn: konta.Polaczenie, ust: UstawieniaLogowania, token: str, stan: str, teraz: datetime
) -> konta.Sesja | None:
    """Sesja danego etapu z tokenu. Brak albo wygaśnięcie daje `None`, bez zapisu w bazie."""
    sesja, _ = sesje.znajdz(conn, ust.klucz_sesji, token or None, teraz=teraz, stan=stan)
    return sesja


def _konto(conn: konta.Polaczenie, konto_id: int) -> konta.Konto:
    konto = konta.konto_po_id(conn, konto_id)
    if konto is None:
        raise ValueError("Sesja wskazuje konto, którego nie ma w bazie.")
    return konto


def _csrf_strony(request: Request, klucz: bytes) -> str:
    """Token formularza przed sesją: ten sam, dopóki ciasteczko jest poprawne, inaczej nowy."""
    obecny = request.cookies.get(sesje.CIASTKO_CSRF, "")
    if obecny and sesje.csrf_logowania_poprawny(klucz, obecny):
        return obecny
    return sesje.csrf_logowania(klucz)


def _strona(request: Request, szablon: str, e: EkranLogowania, status: int = 200) -> Response:
    ust = ustawienia(request)
    token = _csrf_strony(request, ust.klucz_sesji)
    rama = zbuduj_rame(request, ustawienia_z_zadania(request), None)
    odpowiedz = renderuj(szablon, status, rama, token, e)
    _ciastko_bezpieczne(odpowiedz, sesje.CIASTKO_CSRF, token)
    return odpowiedz


def _login_etapu(ust: UstawieniaLogowania, token: str, stan: str) -> str:
    """Login konta z sesji danego etapu, potrzebny tylko do śladu. Pusty, gdy sesji nie ma."""
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, stan, ust.zegar.teraz())
        return "" if sesja is None else _konto(conn, sesja.konto_id).login


def _zapisz_bez_adresu(ust: UstawieniaLogowania, login: str, etap: str) -> None:
    # Klucz adresu jest pusty, więc ślad nie wpływa na dławienie żadnego adresu
    with otwarta_baza(ust) as conn:
        konta.zapisz_logowanie(
            conn,
            teraz=ust.zegar.teraz(),
            login=login,
            adres="",
            klucz_adresu="",
            etap=etap,
            wynik="odmowa",
            powod="brak_adresu_klienta",
        )


def _bez_adresu(request: Request, szablon: str, e: EkranLogowania, etap: str, login: str) -> Response:
    """Każda próba zostawia ślad z etapem, na którym wystąpiła, także ta bez adresu klienta."""
    _zapisz_bez_adresu(ustawienia(request), login, etap)
    komunikat = _blad(_BRAK_ADRESU, "Otwórz stronę przez adres, pod którym działa program.")
    return _strona(request, szablon, replace(e, komunikat=komunikat), status=400)


def _json_slownik(tekst: str) -> dict[str, object]:
    try:
        surowy = json.loads(tekst)
    except json.JSONDecodeError as blad:
        raise Odmowa(
            kod="konto.passkey",
            komunikat="Odpowiedź passkey nie jest poprawnym zapisem.",
            co_dalej="Spróbuj ponownie tym samym kluczem.",
        ) from blad
    if not isinstance(surowy, dict):
        raise Odmowa(
            kod="konto.passkey",
            komunikat="Odpowiedź passkey nie jest obiektem.",
            co_dalej="Spróbuj ponownie tym samym kluczem.",
        )
    return {str(klucz): wartosc for klucz, wartosc in surowy.items()}


def _uszkodzony_klucz_passkey(conn: konta.Polaczenie, konto_id: int) -> bool:
    """Czy któryś klucz passkey konta ma zły zapis. Sprawdza się go przed próbą, bo próba podnosi licznik
    błędów konta jeszcze przed weryfikacją, a zły zapis to błąd danych, nie zła próba osoby.
    Odczyt z bazy stoi poza `try`: zajęta baza kont nie znaczy, że klucz jest zły."""
    wiersze = [wiersz for wiersz in konta.drugie_skladniki(conn, konto_id) if wiersz.rodzaj == passkey.RODZAJ]
    for wiersz in wiersze:
        try:
            dane = json.loads(wiersz.dane)
            if not isinstance(dane, dict):
                raise ValueError("Dane składnika nie są obiektem.")
            skladnik = passkey.z_danych(dane)
            decode_credential_public_key(base64url_to_bytes(skladnik.klucz))
        except (ValueError, TypeError, KeyError, WebAuthnException):
            # W logu jest ślad błędu, bez treści klucza
            _LOG.warning("Passkey konta nr %s ma zły zapis", konto_id, exc_info=True)
            return True
    return False


def _zapisz_wyzwanie(conn: konta.Polaczenie, skrot: str, wyzwanie: str) -> None:
    dane = konta.dane_sesji(conn, skrot)
    konta.zmien_dane_sesji(conn, skrot, {**dane, "wyzwanie": wyzwanie})


# --- hasło -------------------------------------------------------------------


def strona_hasla(request: Request) -> Response:
    return _strona(request, "logowanie.html", EkranLogowania())


def zaloguj_haslem(request: Request, login: str = Form(""), haslo: str = Form("")) -> Response:
    ust = ustawienia(request)
    login = login.strip()
    k = logowanie.klient(request)
    if k is None:
        return _bez_adresu(request, "logowanie.html", EkranLogowania(login=login), "haslo", login)
    teraz = ust.zegar.teraz()
    with otwarta_baza(ust) as conn:
        # Odczyt przed czyszczeniem: wygasła sesja tej samej przeglądarki może przekazać token CSRF
        poprzednia = sesje.wiersz_z_ciasteczka(conn, ust.klucz_sesji, _token(request) or None)
        konta.usun_wygasle_sesje(conn, teraz=teraz)
        wynik = logowanie.sprawdz_haslo(conn, login=login, haslo_podane=haslo, klient=k, teraz=teraz)
        konto_id = wynik.konto_id
        if konto_id is None:
            return _blad_hasla(request, "logowanie.html", EkranLogowania(login=login), wynik.powod)
        konto = _konto(conn, konto_id)
        if not konta.drugie_skladniki(conn, konto.id):
            # Samo hasło nie loguje: konto bez drugiego składnika najpierw dostaje link rejestracji
            komunikat = _blad(
                "Konto nie ma drugiego składnika.",
                "Poproś administratora o nowy link rejestracji: `eliczydlo strona konto-resetuj-2fa LOGIN --config PLIK`.",
            )
            return _strona(request, "logowanie.html", EkranLogowania(login=login, komunikat=komunikat), status=403)
        # Wygasła sesja tej samej osoby przekazuje token CSRF i wybraną firmę; obca osoba nie przejmuje nic
        przejeta: konta.Sesja | None = None
        if (
            poprzednia is not None
            and poprzednia.stan == "zalogowana"
            and poprzednia.konto_id == konto.id
            and sesje.powod_niewaznosci(poprzednia, teraz) is not None
        ):
            przejeta = poprzednia
        token = sesje.zaloz(
            conn,
            ust.klucz_sesji,
            konto_id=konto.id,
            stan="drugi_skladnik",
            entity_id="",
            csrf=sesje.nowy_csrf(),
            teraz=teraz,
            wygasa=teraz + polityka.CZAS_NA_DRUGI_SKLADNIK,
        )
        if przejeta is not None:
            # Nowe logowanie po wygaśnięciu przejmuje token i firmę, więc formularz otwarty przed wygaśnięciem zapisze się
            konta.zmien_dane_sesji(conn, _skrot(ust, token), {"csrf": przejeta.csrf, "firma": przejeta.entity_id})
    odpowiedz = RedirectResponse("/logowanie/drugi-skladnik", status_code=303)
    _ustaw_sesje(odpowiedz, token, polityka.CZAS_NA_DRUGI_SKLADNIK)
    return odpowiedz


def _blad_hasla(request: Request, szablon: str, e: EkranLogowania, powod: str) -> Response:
    if powod == "dlawienie":
        komunikat = _blad("Za dużo błędnych haseł z tego adresu.", "Odczekaj chwilę i spróbuj jeszcze raz.")
        return _strona(request, szablon, replace(e, komunikat=komunikat), status=429)
    if powod == "blokada":
        return _strona(request, szablon, replace(e, komunikat=_blokada_konta()), status=423)
    komunikat = _blad("Zły login albo hasło.", "Wpisz login i hasło jeszcze raz.")
    return _strona(request, szablon, replace(e, komunikat=komunikat), status=401)


# --- drugi składnik -------------------------------------------------------------


def _ekran_drugiego(conn: konta.Polaczenie, konto_id: int, komunikat: Komunikat | None = None) -> EkranLogowania:
    skladniki = konta.drugie_skladniki(conn, konto_id)
    return EkranLogowania(
        komunikat=komunikat,
        ma_passkey=any(s.rodzaj == passkey.RODZAJ for s in skladniki),
    )


def strona_drugiego(request: Request) -> Response:
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, _token(request), "drugi_skladnik", teraz)
        if sesja is None:
            return RedirectResponse("/logowanie", status_code=303)
        e = _ekran_drugiego(conn, sesja.konto_id)
    return _strona(request, "drugi_skladnik.html", e)


def _wynik_totp(
    conn: konta.Polaczenie, ust: UstawieniaLogowania, konto: konta.Konto, kod: str, k: logowanie.Klient, teraz: datetime
) -> logowanie.Wynik:
    return logowanie.sprawdz_drugi(conn, ust.klucz_totp, konto=konto, kod=kod, klient=k, teraz=teraz)


def _wynik_zapasowy(
    conn: konta.Polaczenie, ust: UstawieniaLogowania, konto: konta.Konto, kod: str, k: logowanie.Klient, teraz: datetime
) -> logowanie.Wynik:
    return logowanie.sprawdz_kod_zapasowy(conn, konto=konto, kod=kod, klient=k, teraz=teraz)


def _drugi_skladnik(
    request: Request,
    kod: str,
    wynik_dla: Callable[[konta.Polaczenie, UstawieniaLogowania, konta.Konto, str, logowanie.Klient, datetime], logowanie.Wynik],
) -> Response:
    ust = ustawienia(request)
    k = logowanie.klient(request)
    token = _token(request)
    if k is None:
        login = _login_etapu(ust, token, "drugi_skladnik")
        return _bez_adresu(request, "logowanie.html", EkranLogowania(), "drugi_skladnik", login)
    teraz = ust.zegar.teraz()
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "drugi_skladnik", teraz)
        if sesja is None:
            komunikat = _blad(_SESJA_WYGASLA, "Zaloguj się od nowa.")
            return _strona(request, "logowanie.html", EkranLogowania(komunikat=komunikat), status=401)
        konto = _konto(conn, sesja.konto_id)
        wynik = wynik_dla(conn, ust, konto, kod.strip(), k, teraz)
        return _po_wyniku(request, ust, conn, token, sesja, konto, wynik, teraz, json_odp=False)


def zaloguj_kodem(request: Request, kod: str = Form("")) -> Response:
    return _drugi_skladnik(request, kod, _wynik_totp)


def zaloguj_kodem_zapasowym(request: Request, kod: str = Form("")) -> Response:
    return _drugi_skladnik(request, kod, _wynik_zapasowy)


def _po_wyniku(
    request: Request,
    ust: UstawieniaLogowania,
    conn: konta.Polaczenie,
    token: str,
    sesja: konta.Sesja,
    konto: konta.Konto,
    wynik: logowanie.Wynik,
    teraz: datetime,
    *,
    json_odp: bool,
) -> Response:
    if wynik.powod == "":
        return _zaloguj(request, ust, conn, token, sesja, teraz, json_odp=json_odp)
    if wynik.powod == "blokada":
        # Blokada kończy etap: sesja drugiego składnika przestaje być potrzebna
        konta.usun_sesje(conn, _skrot(ust, token))
        komunikat = _blokada_konta()
        if json_odp:
            odpowiedz: Response = JSONResponse({"blad": komunikat.co_sie_stalo}, status_code=423)
        else:
            odpowiedz = _strona(request, "logowanie.html", EkranLogowania(komunikat=komunikat, login=konto.login), 423)
        _usun_ciastko_sesji(odpowiedz)
        return odpowiedz
    if wynik.powod == "wstrzymane":
        # Limit prób pobrały równoległe żądania, które jeszcze trwają: ta próba nie została sprawdzona.
        komunikat = _blad("Poprzednie próby jeszcze trwają.", "Poczekaj chwilę i wpisz kod jeszcze raz.")
        status = 429
    elif wynik.powod == "brak_skladnika":
        komunikat = _blad("Konto nie ma aplikacji ani klucza do potwierdzenia.", "Zarejestruj drugi składnik linkiem.")
        status = 403
    else:
        komunikat = _blad(
            f"Zły drugi składnik. Do blokady konta zostało prób: {wynik.pozostalo}.",
            "Wpisz kod jeszcze raz.",
        )
        status = 401
    if json_odp:
        return JSONResponse({"blad": komunikat.co_sie_stalo}, status_code=status)
    e = replace(_ekran_drugiego(conn, konto.id), komunikat=komunikat)
    return _strona(request, "drugi_skladnik.html", e, status=status)


def _firma_do_przejecia(request: Request, firma: object) -> str:
    """Firma z wygasłej sesji tej samej osoby, jeśli wciąż jest w rejestrze. Inaczej pusta: wybór firmy trzeba powtórzyć."""
    if not isinstance(firma, str) or not firma:
        return ""
    if any(wpis.id == firma for wpis in wpisy_firm(ustawienia_z_zadania(request))):
        return firma
    return ""


def _zaloguj(
    request: Request,
    ust: UstawieniaLogowania,
    conn: konta.Polaczenie,
    token: str,
    sesja: konta.Sesja,
    teraz: datetime,
    *,
    json_odp: bool,
) -> Response:
    """Zamienia sesję drugiego składnika na zalogowaną. Token CSRF i firma przejmują się z wygaśniętej
    sesji tej przeglądarki, jeśli była tej samej osoby, inaczej powstaje nowy token i brak firmy."""
    skrot_drugi = _skrot(ust, token)
    dane = konta.dane_sesji(conn, skrot_drugi)
    przejety = dane.get("csrf")
    csrf = przejety if isinstance(przejety, str) and len(przejety) >= 16 else sesje.nowy_csrf()
    firma = _firma_do_przejecia(request, dane.get("firma"))
    konta.usun_sesje(conn, skrot_drugi)
    nowa = sesje.zaloz(
        conn,
        ust.klucz_sesji,
        konto_id=sesja.konto_id,
        stan="zalogowana",
        entity_id=firma,
        csrf=csrf,
        teraz=teraz,
        wygasa=teraz + polityka.SESJA_MAKS,
    )
    odpowiedz: Response
    if json_odp:
        odpowiedz = JSONResponse({"przekieruj": _PO_ZALOGOWANIU})
    else:
        odpowiedz = RedirectResponse(_PO_ZALOGOWANIU, status_code=303)
    _ustaw_sesje(odpowiedz, nowa, polityka.SESJA_MAKS)
    return odpowiedz


# --- passkey przy logowaniu ----------------------------------------------------


def opcje_passkey(request: Request) -> Response:
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    token = _token(request)
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "drugi_skladnik", teraz)
        if sesja is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        if _uszkodzony_klucz_passkey(conn, sesja.konto_id):
            return JSONResponse({"blad": _PASSKEY_USZKODZONY}, status_code=409)
        skladniki = logowanie.skladniki_passkey(conn, sesja.konto_id)
        if not skladniki:
            return JSONResponse({"blad": "Konto nie ma zarejestrowanego passkey."}, status_code=409)
        opcje, wyzwanie = passkey.opcje_logowania(rp_id=ust.rp_id, skladniki=skladniki)
        _zapisz_wyzwanie(conn, _skrot(ust, token), wyzwanie)
    return JSONResponse(opcje)


def zaloguj_passkey(request: Request, odpowiedz: str = Form("")) -> Response:
    ust = ustawienia(request)
    k = logowanie.klient(request)
    token = _token(request)
    if k is None:
        _zapisz_bez_adresu(ust, _login_etapu(ust, token, "drugi_skladnik"), "drugi_skladnik")
        return JSONResponse({"blad": _BRAK_ADRESU}, status_code=400)
    teraz = ust.zegar.teraz()
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "drugi_skladnik", teraz)
        if sesja is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        skrot = _skrot(ust, token)
        dane = konta.dane_sesji(conn, skrot)
        wyzwanie = dane.get("wyzwanie")
        # Wyzwanie jest jednorazowe: znika przed weryfikacją, także nieudaną
        konta.zmien_dane_sesji(conn, skrot, {klucz: wartosc for klucz, wartosc in dane.items() if klucz != "wyzwanie"})
        if not isinstance(wyzwanie, str):
            return JSONResponse({"blad": "Najpierw pobierz opcje passkey."}, status_code=400)
        try:
            podpis = _json_slownik(odpowiedz)
        except Odmowa as blad:
            return JSONResponse({"blad": blad.komunikat}, status_code=400)
        konto = _konto(conn, sesja.konto_id)
        if _uszkodzony_klucz_passkey(conn, konto.id):
            return JSONResponse({"blad": _PASSKEY_USZKODZONY}, status_code=409)
        wynik = logowanie.sprawdz_passkey(
            conn,
            konto=konto,
            odpowiedz=podpis,
            wyzwanie=wyzwanie,
            rp_id=ust.rp_id,
            origin=ust.origin,
            klient=k,
            teraz=teraz,
        )
        return _po_wyniku(request, ust, conn, token, sesja, konto, wynik, teraz, json_odp=True)


# --- link rejestracji -----------------------------------------------------------


def strona_linku(request: Request, token: str) -> Response:
    ust = ustawienia(request)
    with otwarta_baza(ust) as conn:
        wazny = konta.link_rejestracji_wazny(conn, konto_logowania.skrot_linku(token), teraz=ust.zegar.teraz())
    if not wazny:
        return _strona(request, "link_niewazny.html", EkranLogowania(), status=404)
    return _strona(request, "link.html", EkranLogowania(link=token))


def uzyj_linku(request: Request, token: str, login: str = Form(""), haslo: str = Form("")) -> Response:
    ust = ustawienia(request)
    login = login.strip()
    e = EkranLogowania(login=login, link=token)
    k = logowanie.klient(request)
    if k is None:
        return _bez_adresu(request, "link.html", e, "rejestracja", login)
    teraz = ust.zegar.teraz()
    with otwarta_baza(ust) as conn:
        wynik = logowanie.sprawdz_haslo(
            conn, login=login, haslo_podane=haslo, klient=k, teraz=teraz, etap="rejestracja"
        )
        konto_id = wynik.konto_id
        if konto_id is None:
            return _blad_hasla(request, "link.html", e, wynik.powod)
        skrot_linku = konto_logowania.skrot_linku(token)
        if not konta.zuzyj_link_rejestracji(conn, skrot_linku, konto_id, teraz=teraz):
            konta.zapisz_logowanie(
                conn,
                teraz=teraz,
                login=login,
                adres=k.adres,
                klucz_adresu=k.klucz,
                etap="rejestracja",
                wynik="odmowa",
                powod="link_niewazny",
            )
            return _strona(request, "link_niewazny.html", EkranLogowania(), status=404)
        konta.zapisz_logowanie(
            conn,
            teraz=teraz,
            login=login,
            adres=k.adres,
            klucz_adresu=k.klucz,
            etap="rejestracja",
            wynik="sukces",
            powod="link_uzyty",
        )
        token_sesji = sesje.zaloz(
            conn,
            ust.klucz_sesji,
            konto_id=konto_id,
            stan="rejestracja",
            entity_id="",
            csrf=sesje.nowy_csrf(),
            teraz=teraz,
            wygasa=teraz + konto_logowania.WAZNOSC_LINKU_REJESTRACJI,
        )
    odpowiedz = RedirectResponse("/logowanie/rejestracja", status_code=303)
    _ustaw_sesje(odpowiedz, token_sesji, konto_logowania.WAZNOSC_LINKU_REJESTRACJI)
    return odpowiedz


# --- rejestracja drugiego składnika ---------------------------------------------


def _ekran_rejestracji(
    ust: UstawieniaLogowania,
    conn: konta.Polaczenie,
    skrot: str,
    konto: konta.Konto,
    komunikat: Komunikat | None,
) -> EkranLogowania:
    """Ekran rejestracji. Kody zapasowe wychodzą z sesji i nie wracają przy kolejnym wejściu."""
    dane = dict(konta.dane_sesji(conn, skrot))
    pokaz = dane.pop("kody", None)
    zmieniono = pokaz is not None
    oczekujacy = dane.get("totp")
    if isinstance(oczekujacy, dict):
        sekret = totp.odszyfruj(ust.klucz_totp, konto.id, oczekujacy)
    else:
        sekret = totp.nowy_sekret()
        dane["totp"] = totp.zaszyfruj(ust.klucz_totp, konto.id, sekret)
        zmieniono = True
    if zmieniono:
        konta.zmien_dane_sesji(conn, skrot, dane)
    kody_do_pokazania = tuple(str(kod) for kod in pokaz) if isinstance(pokaz, list) else ()
    czynnosci: tuple[Czynnosc, ...] = ()
    if kody_do_pokazania:
        czynnosci = (
            Czynnosc(
                etykieta="Zapisz jako plik",
                adres=_ADRES_KODOW,
                rodzaj=RodzajCzynnosci.POBRANIE,
                nazwa_pobrania="kody-zapasowe.txt",
                pola=tuple(("kod", kod) for kod in kody_do_pokazania),
            ),
            Czynnosc(etykieta="Drukuj", adres="", rodzaj=RodzajCzynnosci.DRUK),
        )
    return EkranLogowania(
        komunikat=komunikat,
        login=konto.login,
        qr=Markup(totp.kod_qr_svg(totp.uri(sekret, konto.login))),
        sekret=sekret,
        kody=kody_do_pokazania,
        kody_czynnosci=czynnosci,
    )


def strona_rejestracji(request: Request) -> Response:
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    token = _token(request)
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "rejestracja", teraz)
        if sesja is None:
            return RedirectResponse("/logowanie", status_code=303)
        e = _ekran_rejestracji(ust, conn, _skrot(ust, token), _konto(conn, sesja.konto_id), None)
    return _strona(request, "rejestracja.html", e)


def rejestruj_totp(request: Request, kod: str = Form("")) -> Response:
    # Rejestracja nie wymaga adresu klienta: działa w sesji, którą otwiera użycie linku z adresem, i nic nie loguje
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    token = _token(request)
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "rejestracja", teraz)
        if sesja is None:
            return RedirectResponse("/logowanie", status_code=303)
        skrot = _skrot(ust, token)
        try:
            rejestracja.dodaj_totp(
                conn,
                klucz_totp=ust.klucz_totp,
                konto_id=sesja.konto_id,
                skrot_sesji=skrot,
                dane_sesji=konta.dane_sesji(conn, skrot),
                kod=kod.strip(),
                teraz=teraz,
            )
        except Odmowa as blad:
            if blad.kod != "strona.totp_zly_kod":
                raise
            e = _ekran_rejestracji(ust, conn, skrot, _konto(conn, sesja.konto_id), _blad(blad.komunikat, blad.co_dalej))
            return _strona(request, "rejestracja.html", e, status=422)
    return RedirectResponse("/logowanie/rejestracja", status_code=303)


def opcje_rejestracji_passkey(request: Request) -> Response:
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    token = _token(request)
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "rejestracja", teraz)
        if sesja is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        konto = _konto(conn, sesja.konto_id)
        opcje, wyzwanie = passkey.opcje_rejestracji(
            rp_id=ust.rp_id,
            login=konto.login,
            konto_id=konto.id,
            istniejace=logowanie.skladniki_passkey(conn, konto.id),
        )
        _zapisz_wyzwanie(conn, _skrot(ust, token), wyzwanie)
    return JSONResponse(opcje)


def zarejestruj_passkey(request: Request, odpowiedz: str = Form("")) -> Response:
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    token = _token(request)
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "rejestracja", teraz)
        if sesja is None:
            return JSONResponse({"blad": _SESJA_WYGASLA}, status_code=401)
        skrot = _skrot(ust, token)
        dane = dict(konta.dane_sesji(conn, skrot))
        wyzwanie = dane.pop("wyzwanie", None)
        konta.zmien_dane_sesji(conn, skrot, dane)
        if not isinstance(wyzwanie, str):
            return JSONResponse({"blad": "Najpierw pobierz opcje passkey."}, status_code=400)
        try:
            rejestracja.dodaj_passkey(
                conn,
                konto_id=sesja.konto_id,
                skrot_sesji=skrot,
                dane_sesji=dane,
                wyzwanie=wyzwanie,
                odpowiedz=_json_slownik(odpowiedz),
                rp_id=ust.rp_id,
                origin=ust.origin,
                teraz=teraz,
            )
        except Odmowa as blad:
            # Zły podpis to odmowa klucza. Inne odmowy, np. wygasła sesja w tym samym zapisie, mają swój status.
            status = 400 if blad.kod == "konto.passkey" else status_odmowy(blad.opis())
            return JSONResponse({"blad": blad.komunikat}, status_code=status)
    return JSONResponse({"przekieruj": "/logowanie/rejestracja"})


async def pobierz_kody(request: Request) -> Response:
    """Kody z formularza jako załącznik. Serwer niczego nie zapisuje: kody tylko się przepisują.

    Plik powstaje tylko z pełnego zestawu poprawnych kodów: kodów nie da się pokazać drugi raz, więc niepełny plik byłby stratą.
    """
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    formularz = await request.form()
    wartosci = formularz.getlist("kod")
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, _token(request), "rejestracja", teraz)
        if sesja is None:
            return RedirectResponse("/logowanie", status_code=303)
        login = _konto(conn, sesja.konto_id).login
    if len(wartosci) != kody.LICZBA_KODOW or not all(
        isinstance(wartosc, str) and kody.wyglada_na_kod(wartosc) for wartosc in wartosci
    ):
        raise Odmowa(
            kod="strona.kody_niepelne",
            komunikat="Kody zapasowe w formularzu są niepełne albo uszkodzone, więc plik nie powstał.",
            co_dalej=(
                "Kody pokazują się tylko raz. Jeśli nie masz ich zapisanych, poproś administratora o reset drugiego składnika: "
                "`eliczydlo strona konto-resetuj-2fa LOGIN --config PLIK`."
            ),
        ).z_polem("kod")
    podane = tuple(wartosc for wartosc in wartosci if isinstance(wartosc, str))
    return Response(
        kody.plik_kodow(login, podane),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": 'attachment; filename="kody-zapasowe.txt"',
            "X-Content-Type-Options": "nosniff",
        },
    )


def zakoncz_rejestracje(request: Request) -> Response:
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    token = _token(request)
    with otwarta_baza(ust) as conn:
        sesja = _sesja_etapu(conn, ust, token, "rejestracja", teraz)
        if sesja is None:
            return RedirectResponse("/logowanie", status_code=303)
        skrot = _skrot(ust, token)
        try:
            rejestracja.zakoncz(conn, skrot_sesji=skrot, konto_id=sesja.konto_id)
        except Odmowa as blad:
            e = _ekran_rejestracji(ust, conn, skrot, _konto(conn, sesja.konto_id), _blad(blad.komunikat, blad.co_dalej))
            return _strona(request, "rejestracja.html", e, status=409)
    odpowiedz = RedirectResponse("/logowanie", status_code=303)
    _usun_ciastko_sesji(odpowiedz)
    return odpowiedz


# --- sesja zalogowana -----------------------------------------------------------


def przedluz_sesje(request: Request) -> Response:
    """Pisanie przedłuża bezczynność o 30 min na serwerze. Limit 12 h od logowania się nie zmienia.

    Strona lokalna i kopia nie mają logowania ani bezczynności: sesja to wpis w pamięci bez czasu, więc nie ma
    czego przedłużać. Straże sesji i CSRF już przeszły, a odpowiedź jest taka sama w każdym trybie.
    """
    if ustawienia_z_zadania(request).tryb is not Tryb.SERWER:
        return Response(status_code=204)
    ust = ustawienia(request)
    with otwarta_baza(ust) as conn:
        sesje.przedluz(conn, ust.klucz_sesji, _token(request), teraz=ust.zegar.teraz())
    return Response(status_code=204)


def wyloguj(request: Request) -> Response:
    """Usuwa sesję z bazy: zachowane ciasteczko przestaje działać. Wylogowanie zostaje w dzienniku logowań."""
    ust = ustawienia(request)
    teraz = ust.zegar.teraz()
    k = logowanie.klient(request)
    with otwarta_baza(ust) as conn:
        skrot = _skrot(ust, _token(request))
        sesja = konta.sesja_po_skrocie(conn, skrot)
        konta.usun_sesje(conn, skrot)
        if sesja is not None:
            konta.zapisz_logowanie(
                conn,
                teraz=teraz,
                login=_konto(conn, sesja.konto_id).login,
                adres=k.adres if k is not None else "",
                klucz_adresu=k.klucz if k is not None else "",
                etap="wylogowanie",
                wynik="sukces",
                powod="wylogowanie",
            )
    odpowiedz = RedirectResponse("/logowanie", status_code=303)
    _usun_ciastko_sesji(odpowiedz)
    return odpowiedz


_TRASY: tuple[tuple[str, str, Callable[..., object]], ...] = (
    ("/logowanie", "GET", strona_hasla),
    ("/logowanie", "POST", zaloguj_haslem),
    ("/logowanie/drugi-skladnik", "GET", strona_drugiego),
    ("/logowanie/drugi-skladnik", "POST", zaloguj_kodem),
    ("/logowanie/kod-zapasowy", "POST", zaloguj_kodem_zapasowym),
    ("/logowanie/passkey/opcje", "POST", opcje_passkey),
    ("/logowanie/passkey", "POST", zaloguj_passkey),
    ("/logowanie/link/{token}", "GET", strona_linku),
    ("/logowanie/link/{token}", "POST", uzyj_linku),
    ("/logowanie/rejestracja", "GET", strona_rejestracji),
    ("/logowanie/rejestracja/totp", "POST", rejestruj_totp),
    ("/logowanie/rejestracja/passkey/opcje", "POST", opcje_rejestracji_passkey),
    ("/logowanie/rejestracja/passkey", "POST", zarejestruj_passkey),
    (_ADRES_KODOW, "POST", pobierz_kody),
    ("/logowanie/rejestracja/koniec", "POST", zakoncz_rejestracje),
    ("/wyloguj", "POST", wyloguj),
)


def podlacz_logowanie(aplikacja: FastAPI) -> None:
    """Podłącza logowanie do aplikacji serwera: ustawienia, magazyn sesji i trasy.

    Strona lokalna nie ma logowania, więc dla innego trybu nic nie robi. Magazyn sesji zastępuje pusty
    słownik z fabryki, który czytają straże."""
    ust_obj: object = aplikacja.state.ustawienia
    if not isinstance(ust_obj, UstawieniaStrony):
        raise ValueError("Logowanie podłącza się po zapisaniu ustawień strony w aplikacji.")
    if ust_obj.tryb is not Tryb.SERWER:
        return
    ust = czytaj_ustawienia(ust_obj)
    aplikacja.state.logowanie = ust
    aplikacja.state.sesje = MagazynSesji(ust)
    for sciezka, metoda, endpoint in _TRASY:
        aplikacja.add_api_route(sciezka, endpoint, methods=[metoda])
