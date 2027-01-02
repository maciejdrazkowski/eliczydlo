"""Strona Więcej: grupy działów spoza paska, stan danych, motyw i zamknięcie programu.

Strona niczego nie liczy. Grupy idą z ramy. Motyw to formularz na tej stronie, który zapisuje operację programu
`rdzen.motyw_ustaw` bez otwierania firmy, a zamknięcie programu to czynność z ramy, którą strona tylko wskazuje.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from starlette.responses import RedirectResponse, Response

from eliczydlo import __version__
from eliczydlo.moduly.rdzen.operacje import NAZWY_MOTYWU
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko, sesja
from eliczydlo.operacje.wejscie_danych import FormyDaty, z_tekstow
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.silnik.baza import BladBazy
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.strona.dzialy import adres_operacji
from eliczydlo.strona.firmy import dostep, firma_otwieralna
from eliczydlo.strona.odmowy import status_formularza
from eliczydlo.strona.przeklad import komunikat_z_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony, ustawienia_z_zadania
from eliczydlo.strona.widok import GrupaMenu, Komunikat, Rama, Ton

MOTYW_KLUCZ = "rdzen.motyw_ustaw"
# Etykiety motywu z rejestru, kluczowane tym, co trzyma okno.toml
_NAZWY_MOTYWU = {motyw.value: nazwa for motyw, nazwa in NAZWY_MOTYWU}
# Id zapisu tworzy formularz na stronie, a zapis go sprawdza, tak jak operacje
_ID_POLECENIA = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class WyborMotywu:
    kod: str  # nazwa członka `Motyw`, bo tę wartość przyjmuje pole formularza
    nazwa: str
    zaznaczony: bool  # bieżący motyw z okno.toml


@dataclass(frozen=True, slots=True)
class EkranWiecej:
    komunikat: Komunikat | None = None  # szablon bazowy czyta `e.komunikat`
    wersja: str = ""
    # Wybór motywu i id zapisu są puste, gdy motyw nie zmienia się w tym trybie: na serwerze i w kopii
    wybor_motywu: tuple[WyborMotywu, ...] = ()
    id_polecenia: str = ""


def podlacz_wiecej(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/wiecej", _wiecej, methods=["GET"], name="wiecej")
    # Zapis motywu istnieje tylko na tym komputerze: na serwerze i w kopii trasy nie ma, więc POST daje 404
    if aplikacja.state.ustawienia.tryb is Tryb.LOKALNY:
        aplikacja.add_api_route("/wiecej/motyw", _zapisz_motyw, methods=["POST"], name="wiecej-motyw")


def _wiecej(request: Request) -> Response:
    return _strona(request, 200)


async def _zapisz_motyw(request: Request) -> Response:
    # Straż sesji i CSRF działa przed tą trasą. Motyw to operacja programu, więc firmy w sesji nie trzeba
    sr = _srodowisko(request)
    op = sr.rejestr.operacja(MOTYW_KLUCZ)
    form = await request.form()
    identyfikator = form.get("id_polecenia", "")
    if not isinstance(identyfikator, str) or _ID_POLECENIA.fullmatch(identyfikator) is None:
        raise Odmowa(
            kod="strona.zly_id_polecenia",
            komunikat="Formularz nie ma poprawnego identyfikatora zapisu.",
            co_dalej="Odśwież stronę i wyślij formularz jeszcze raz.",
        )
    wybrany = form.get("motyw", "")
    wejscie = z_tekstow(op, {"motyw": wybrany if isinstance(wybrany, str) else ""}, {}, FormyDaty.KALENDARZ)
    if isinstance(wejscie, tuple):
        return _strona_z_odmowa(request, wejscie)
    wykonawca = Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA)
    wyk = wykonaj(sr, Zlecenie(config=None, wykonawca=wykonawca, op=op, dane=wejscie, id_polecenia=identyfikator))
    if wyk.stan is StanWykonania.ODMOWA and wyk.odmowa is not None:
        return _strona_z_odmowa(request, (wyk.odmowa,))
    if wyk.stan is not StanWykonania.WYKONANE:
        raise Odmowa(
            kod="operacje.blad_programu",
            komunikat="Motywu nie udało się zapisać z powodu błędu programu.",
            co_dalej="Zgłoś kod operacje.blad_programu.",
        )
    # Motyw stoi na `<html data-motyw>`, więc po zapisie strona przechodzi całym dokumentem, a kod niesie adres
    return RedirectResponse("/wiecej?" + urlencode({"motyw": wejscie.motyw.value}), status_code=303)


def _strona_z_odmowa(request: Request, odmowy: tuple[OpisOdmowy, ...]) -> Response:
    # Odmowa zapisu wraca na stronę Więcej z komunikatem: błąd pola daje 422, odmowa programu 409
    return _strona(request, status_formularza(odmowy), komunikat_z_odmowy(odmowy[0]))


def _strona(request: Request, status: int, komunikat: Komunikat | None = None) -> Response:
    ust = ustawienia_z_zadania(request)
    rama = _rama(request, ust)
    lokalnie = ust.tryb is Tryb.LOKALNY
    e = EkranWiecej(
        komunikat=komunikat or _komunikat_motywu(request),
        wersja=__version__,
        wybor_motywu=_wybor_motywu(rama.motyw) if lokalnie else (),
        id_polecenia=_srodowisko(request).nowe_id() if lokalnie else "",
    )
    return renderuj("wiecej.html", status, rama, csrf_tokenu(request), e)


def _wybor_motywu(biezacy: str) -> tuple[WyborMotywu, ...]:
    # Kod to nazwa członka, bo tak pole formularza przyjmuje wybór. Zaznaczenie porównuje wartość z okno.toml
    return tuple(
        WyborMotywu(kod=motyw.name, nazwa=nazwa, zaznaczony=motyw.value == biezacy) for motyw, nazwa in NAZWY_MOTYWU
    )


def _komunikat_motywu(request: Request) -> Komunikat | None:
    # Po zapisie adres niesie kod motywu. Tylko znane kody dają tekst, więc cudzy adres nic nie wpisze na stronę
    nazwa = _NAZWY_MOTYWU.get(request.query_params.get("motyw", ""))
    if nazwa is None:
        return None
    return Komunikat(ton=Ton.ZWYKLY, co_sie_stalo=f"Motyw ustawiony: {nazwa}.")


def _rama(request: Request, ust: UstawieniaStrony) -> Rama:
    rama = _rama_z_firma(request, ust)
    # Motyw ma własny formularz na tej stronie, więc jego pozycja operacji nie stoi obok niego
    return replace(rama, wiecej=_bez_motywu(rama.wiecej))


def _rama_z_firma(request: Request, ust: UstawieniaStrony) -> Rama:
    # Grupy firmy idą z ramy tylko wtedy, gdy jej baza wolno się otworzyć. Inaczej (brak firmy, STARA, ZAGUBIONA,
    # BRAK, uszkodzona albo bez kopii) strona zostaje bez grup, a wersja i zamknięcie programu zostają
    if firma_otwieralna(request):
        try:
            return _rama_firmy(request)
        except (Odmowa, BladBazy):
            # Baza zmieniła się po sprawdzeniu i nie daje się otworzyć: to samo co przy braku firmy
            pass
    return zbuduj_rame(request, ust, None)


def _bez_motywu(grupy: tuple[GrupaMenu, ...]) -> tuple[GrupaMenu, ...]:
    adres = adres_operacji(MOTYW_KLUCZ)
    wynik: list[GrupaMenu] = []
    for grupa in grupy:
        # Adres pozycji niesie miesiąc za `?`, więc porównuje się sama trasa
        pozostale = tuple(pozycja for pozycja in grupa.pozycje if pozycja.adres.partition("?")[0] != adres)
        if pozostale:
            wynik.append(replace(grupa, pozycje=pozostale))
    return tuple(wynik)


def _srodowisko(request: Request) -> Srodowisko:
    sr: object = request.app.state.srodowisko
    if not isinstance(sr, Srodowisko):
        raise ValueError("Fabryka strony nie zapisała środowiska w app.state.srodowisko.")
    return sr


def _rama_firmy(request: Request) -> Rama:
    # Grupy zależą od tego, co firma prowadzi, więc ramę liczy się z kontekstu firmy jak na każdym ekranie
    sr = _srodowisko(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA)
    with sesja(sr, d.config, wykonawca, tylko_odczyt=True) as k:
        return zbuduj_rame(request, ustawienia_z_zadania(request), k)
