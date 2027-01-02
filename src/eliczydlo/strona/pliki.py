"""Pliki strony: znalezienie pliku w bazie firmy, pobranie, archiwum z kilku plików i wgranie.

Wiersz pliku leży w tabeli `plik` bazy firmy, a w adresie stoi jego klucz, nigdy numer wiersza.
Każde pobranie idzie jako `application/octet-stream`, żeby przeglądarka nie wykonywała treści.
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.datastructures import UploadFile

from eliczydlo.moduly.rdzen import usluga_o_programie
from eliczydlo.moduly.rdzen.usluga_pliki import sciezka_na_dysku, zamiany_korzeni
from eliczydlo.operacje.srodowisko import Srodowisko, sesja
from eliczydlo.silnik.baza.plik import plik_po_kluczu
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.strona.firmy import dostep
from eliczydlo.strona.straze import tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

_TYP_POBRANIA = "application/octet-stream"
_NAGLOWKI_POBRANIA = {"X-Content-Type-Options": "nosniff"}
# Strona oddaje tylko te rozszerzenia. Typu nie zgadujemy z treści, więc lista pilnuje, co wolno pobrać.
ROZSZERZENIA_POBIERANIA: frozenset[str] = frozenset(
    {".pdf", ".csv", ".xml", ".zip", ".md", ".txt", ".json", ".ics", ".png", ".jpg", ".jpeg"}
)
_PORCJA = 64 * 1024
_STEROWANIE = re.compile(r"[\x00-\x1f\x7f]")
# Ten sam limit co kopia w `rdzen.kopia`: archiwum składa się w pamięci, więc większy plik się tu nie zmieści.
LIMIT_POBRANIA_BAJTOW = 256 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PlikDoPobrania:
    klucz: str
    nazwa: str
    typ_mime: str
    sciezka: Path


def znajdz_plik(k: Kontekst, klucz: str, *, kopia: bool) -> PlikDoPobrania:
    # Szukamy tylko w bazie tej firmy, więc klucz z innej firmy nie znajdzie się tutaj.
    # W kopii plik bierze się tylko z katalogu kopii, bo kolumna `sciezka` wskazuje pliki bieżących ksiąg.
    wiersz = plik_po_kluczu(k.conn, klucz)
    if wiersz is None:
        raise Odmowa(
            kod="strona.brak_pliku",
            komunikat="Ta firma nie ma pliku o takim adresie.",
            co_dalej="Otwórz plik ponownie z ekranu, z którego go wzięto.",
        )
    nazwa, typ_mime, sciezka = wiersz
    if kopia:
        plik = k.katalog_plikow / klucz
        if not plik.is_file():
            raise Odmowa(
                kod="strona.brak_pliku",
                komunikat=f"Kopia tej firmy nie zawiera załącznika „{nazwa}”.",
                co_dalej="Pobierz kopię jeszcze raz po połączeniu z serwerem.",
            )
        return PlikDoPobrania(klucz=klucz, nazwa=nazwa, typ_mime=typ_mime, sciezka=plik)
    if sciezka is None:
        raise Odmowa(
            kod="strona.plik_bez_sciezki",
            komunikat=f"Plik „{nazwa}” nie ma zapisanej ścieżki na dysku.",
            co_dalej="Ponów zapis pliku z listy brakujących plików.",
        )
    # Zamiana korzenia z configu mapuje ścieżkę zapisaną przed przeniesieniem na miejsce na tym komputerze.
    miejsce = sciezka_na_dysku(sciezka, zamiany_korzeni(k.config))
    pobranie = PlikDoPobrania(klucz=klucz, nazwa=nazwa, typ_mime=typ_mime, sciezka=miejsce)
    # Ścieżka z innego systemu nie wskazuje pliku na tym komputerze, więc strona jej nie otwiera.
    if not miejsce.is_absolute():
        raise _brak_na_dysku(pobranie)
    return pobranie


def nazwa_do_pobrania(nazwa: str, teraz: datetime) -> str:
    """Nazwa z datą i godziną przed rozszerzeniem. Ponowne pobranie nie zastępuje wtedy poprzedniego pliku."""
    sciezka = PurePosixPath(nazwa)
    return f"{sciezka.stem} {_stempel(teraz)}{sciezka.suffix}"


def nazwa_archiwum(teraz: datetime) -> str:
    """Nazwa ZIP z pobraniem wszystkich plików, z datą i godziną, jak przy pojedynczym pliku."""
    return f"pliki {_stempel(teraz)}.zip"


def odpowiedz_plikiem(p: PlikDoPobrania, korzenie: tuple[Path, ...], teraz: datetime) -> Response:
    plik = _sprawdzony_plik(p, korzenie)
    _sprawdz_limit(plik.stat().st_size)
    return FileResponse(
        plik,
        media_type=_TYP_POBRANIA,
        filename=nazwa_do_pobrania(p.nazwa, teraz),
        content_disposition_type="attachment",
        headers=_NAGLOWKI_POBRANIA,
    )


def odpowiedz_wyniku(plik: Plik, limit_bajtow: int, teraz: datetime) -> Response:
    """Plik z wyniku operacji odczytu (`WynikPlik`) idzie od razu jako pobranie.

    Odczyt niczego nie zapisuje, więc plik nie trafia do tabeli `plik`. Limit operacji i limit pobrania obowiązują jak przy pliku z dysku.
    """
    if len(plik.tresc) > limit_bajtow:
        raise Odmowa(
            kod="strona.plik_za_duzy",
            komunikat=f"Wynik ma {len(plik.tresc)} bajtów, a limit tej operacji to {limit_bajtow}.",
            co_dalej="Uruchom operację w wierszu poleceń z opcją --zapisz-do.",
        )
    _sprawdz_limit(len(plik.tresc))
    return Response(
        content=plik.tresc,
        media_type=_TYP_POBRANIA,
        headers={
            **_NAGLOWKI_POBRANIA,
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(nazwa_do_pobrania(plik.nazwa, teraz))}",
        },
    )


def _rozne_nazwy(nazwy: list[str]) -> list[str]:
    """Nazwy w archiwum bez powtórzeń. Dwa wpisy o jednej nazwie po rozpakowaniu dają jeden plik, więc drugi dostaje numer.

    Wielkość liter się nie liczy, bo na Windows `A.pdf` i `a.pdf` to ten sam plik.
    """
    zajete: set[str] = set()
    wynik: list[str] = []
    for nazwa in nazwy:
        sciezka = PurePosixPath(nazwa)
        kandydat, numer = nazwa, 2
        while kandydat.casefold() in zajete:
            kandydat = f"{sciezka.stem} ({numer}){sciezka.suffix}"
            numer += 1
        zajete.add(kandydat.casefold())
        wynik.append(kandydat)
    return wynik


def odpowiedz_archiwum(
    pliki: tuple[PlikDoPobrania, ...], korzenie: tuple[Path, ...], teraz: datetime
) -> Response:
    sprawdzone = tuple(_sprawdzony_plik(p, korzenie) for p in pliki)
    _sprawdz_limit(sum(plik.stat().st_size for plik in sprawdzone))
    bufor = io.BytesIO()
    with zipfile.ZipFile(bufor, "w", compression=zipfile.ZIP_DEFLATED) as archiwum:
        for nazwa, plik in zip(_rozne_nazwy([p.nazwa for p in pliki]), sprawdzone, strict=True):
            archiwum.write(plik, arcname=nazwa)
    # Nazwa archiwum składa się wyłącznie z cyfr i liter ASCII, więc nie trzeba jej kodować.
    return Response(
        content=bufor.getvalue(),
        media_type=_TYP_POBRANIA,
        headers={**_NAGLOWKI_POBRANIA, "Content-Disposition": f'attachment; filename="{nazwa_archiwum(teraz)}"'},
    )


async def wczytaj_plik(pole: UploadFile, limit_bajtow: int) -> Plik:
    nazwa = _nazwa_wgrywana(pole.filename)
    porcje: list[bytes] = []
    rozmiar = 0
    while porcja := await pole.read(_PORCJA):
        rozmiar += len(porcja)
        # Przerwanie w trakcie czytania nie wczytuje reszty pliku do pamięci.
        if rozmiar > limit_bajtow:
            raise Odmowa(
                kod="strona.plik_za_duzy",
                komunikat=f"Plik jest większy niż {limit_bajtow} bajtów.",
                co_dalej="Wgraj mniejszy plik.",
            )
        porcje.append(porcja)
    # Typ podaje przeglądarka, więc nie zapisujemy go jako prawdy o pliku.
    return Plik(nazwa=nazwa, typ_mime=_TYP_POBRANIA, tresc=b"".join(porcje))


def _sprawdzony_plik(p: PlikDoPobrania, korzenie: tuple[Path, ...]) -> Path:
    try:
        plik = p.sciezka.resolve(strict=True)
    except (OSError, RuntimeError) as blad:
        raise _brak_na_dysku(p) from blad
    if not plik.is_file():
        raise _brak_na_dysku(p)
    # Dowiązanie wskazujące poza dozwolone katalogi wychodzi tu jako obcy plik, bo liczy się miejsce docelowe.
    if not any(plik.is_relative_to(korzen.resolve()) for korzen in korzenie):
        dowiazanie = f", a wskazuje na {plik}" if plik != p.sciezka else ""
        raise Odmowa(
            kod="strona.plik_poza_danymi",
            komunikat=(
                f"Plik „{p.nazwa}” leży w {p.sciezka}{dowiazanie}, poza katalogami, z których ta firma oddaje pliki."
            ),
            co_dalej="Przenieś plik do jednego z katalogów: " + ", ".join(str(k) for k in korzenie) + ".",
        )
    rozszerzenie = PurePosixPath(p.nazwa).suffix.lower()
    if rozszerzenie not in ROZSZERZENIA_POBIERANIA:
        raise Odmowa(
            kod="strona.zly_typ_pliku",
            komunikat=f"Strona nie oddaje plików typu „{rozszerzenie}”.",
            co_dalej="Otwórz plik w programie, który go utworzył.",
        )
    return plik


def _brak_na_dysku(p: PlikDoPobrania) -> Odmowa:
    return Odmowa(
        kod="strona.brak_pliku",
        komunikat=f"Pliku „{p.nazwa}” nie ma na dysku.",
        co_dalej="Przywróć plik na dysk albo ponów zapis z listy brakujących plików.",
    )


def _nazwa_wgrywana(nazwa: str | None) -> str:
    """Sama nazwa pliku. Ścieżka z przeglądarki nie może wskazać katalogu poza danymi firmy."""
    czysta = _STEROWANIE.sub("", (nazwa or "").replace("\\", "/"))
    wynik = PurePosixPath(czysta).name.strip()
    if wynik in {"", ".", ".."}:
        raise Odmowa(
            kod="strona.plik_bez_nazwy",
            komunikat="Wgrany plik nie ma nazwy.",
            co_dalej="Wybierz plik z dysku i spróbuj ponownie.",
        )
    return wynik


def _stempel(teraz: datetime) -> str:
    return teraz.strftime("%Y-%m-%d %H%M%S")


def _sprawdz_limit(rozmiar: int) -> None:
    if rozmiar > LIMIT_POBRANIA_BAJTOW:
        raise Odmowa(
            kod="strona.plik_za_duzy",
            komunikat=f"Pobierany plik albo ich suma ma {rozmiar} bajtów, a limit to {LIMIT_POBRANIA_BAJTOW}.",
            co_dalej="Pobierz pliki osobno.",
        )


def _otworz_w_systemie(sciezka: Path) -> None:
    # Program systemowy dostaje ścieżkę i nie zwraca wyniku, więc strona nie czeka na jego zamknięcie
    if sys.platform == "win32":
        os.startfile(sciezka)
    else:
        subprocess.Popen(["xdg-open", str(sciezka)])


def _srodowisko(request: Request) -> Srodowisko:
    sr: object = request.app.state.srodowisko
    if not isinstance(sr, Srodowisko):
        raise ValueError("Fabryka strony nie zapisała Srodowisko w app.state.srodowisko.")
    return sr


@contextmanager
def _firma(request: Request) -> Iterator[Kontekst]:
    # Pliki czyta się z bazy firmy z sesji, tak jak operacje, i tylko do odczytu
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    with sesja(_srodowisko(request), d.config, wykonawca, tylko_odczyt=True) as k:
        yield k


# Klucze `[sciezki]` configu, z których stary program oddaje pliki (`klienci/korzenie_plikow.py`). Baza i xsd się tu nie liczą.
_KLUCZE_KORZENI_CONFIGU = ("eksport", "biezace")


def korzenie_pobierania(k: Kontekst, *, kopia: bool) -> tuple[Path, ...]:
    """Katalogi, z których strona oddaje pliki firmy. Plik spoza nich to odmowa, a nie oddanie.

    W KOPIA tylko katalog plików kopii, bo bieżące księgi są poza zasięgiem trybu tylko do odczytu. Poza KOPIA:
    katalog plików firmy (tam trafiają nowe załączniki) oraz `eksport` i `biezace` z jej configu. Brak klucza albo
    configu zawęża listę, nigdy jej nie poszerza.
    """
    if kopia:
        return (k.katalog_plikow,)
    return (k.katalog_plikow, *_korzenie_z_configu(k.config))


def _korzenie_z_configu(config: Path) -> tuple[Path, ...]:
    if not config.is_file():
        return ()
    with config.open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    sciezki = dane.get("sciezki")
    if not isinstance(sciezki, dict):
        return ()
    korzenie: list[Path] = []
    for klucz in _KLUCZE_KORZENI_CONFIGU:
        wartosc = sciezki.get(klucz)
        if isinstance(wartosc, str) and wartosc:
            # Względna ścieżka liczy się od katalogu configu, tak jak `Konfiguracja.sciezka` w starym programie
            korzenie.append(config.parent / wartosc)
    return tuple(korzenie)


def _korzenie(request: Request, k: Kontekst) -> tuple[Path, ...]:
    return korzenie_pobierania(k, kopia=_w_kopii(request))


def _w_kopii(request: Request) -> bool:
    ust: object = request.app.state.ustawienia
    if not isinstance(ust, UstawieniaStrony):
        raise ValueError("Fabryka strony nie zapisała UstawieniaStrony w app.state.ustawienia.")
    return ust.tryb is Tryb.KOPIA


def _bez_tresci() -> Response:
    return Response(status_code=204, headers={"HX-Push-Url": "false"})


def _pobierz(request: Request, klucz: str) -> Response:
    with _firma(request) as k:
        return odpowiedz_plikiem(znajdz_plik(k, klucz, kopia=_w_kopii(request)), _korzenie(request, k), k.zegar.teraz())


def _pobierz_wszystkie(request: Request) -> Response:
    _wymagaj_trybu(request, Tryb.SERWER)
    klucze = request.query_params.getlist("klucz")
    if not klucze:
        raise Odmowa(
            kod="strona.brak_pliku",
            komunikat="Nie wybrano żadnego pliku.",
            co_dalej="Wybierz pliki z wyniku operacji i spróbuj ponownie.",
        )
    with _firma(request) as k:
        pliki = tuple(znajdz_plik(k, kl, kopia=_w_kopii(request)) for kl in klucze)
        return odpowiedz_archiwum(pliki, _korzenie(request, k), k.zegar.teraz())


def _otworz(request: Request, klucz: str) -> Response:
    _wymagaj_trybu(request, Tryb.LOKALNY, Tryb.KOPIA)
    with _firma(request) as k:
        _otworz_w_systemie(_sprawdzony_plik(znajdz_plik(k, klucz, kopia=_w_kopii(request)), _korzenie(request, k)))
    return _bez_tresci()


def _pokaz(request: Request, klucz: str) -> Response:
    _wymagaj_trybu(request, Tryb.LOKALNY, Tryb.KOPIA)
    with _firma(request) as k:
        sciezka = _sprawdzony_plik(znajdz_plik(k, klucz, kopia=_w_kopii(request)), _korzenie(request, k))
        _otworz_w_systemie(sciezka.parent)
    return _bez_tresci()


def _otworz_program(request: Request, miejsce: str) -> Response:
    # Folder bierze usługa z configu i bazy firmy, nigdy z żądania. Tryb serwera nie ma folderów do otwarcia.
    _wymagaj_trybu(request, Tryb.LOKALNY)
    if miejsce not in usluga_o_programie.MIEJSCA:
        raise HTTPException(status_code=404)
    with _firma(request) as k:
        _otworz_w_systemie(usluga_o_programie.katalog_miejsca(k, miejsce))
    return _bez_tresci()


def _wymagaj_trybu(request: Request, *dozwolone: Tryb) -> None:
    # Tryb serwera nie ma archiwum lokalnego i programu do otwierania, więc takie trasy tam nie istnieją
    ust: object = request.app.state.ustawienia
    if not isinstance(ust, UstawieniaStrony) or ust.tryb not in dozwolone:
        raise HTTPException(status_code=404)


def podlacz_pliki(aplikacja: FastAPI) -> None:
    # Trasa stała idzie przed `/pliki/{klucz}`, bo inaczej `wszystkie` uznano by za klucz
    aplikacja.add_api_route("/pliki/wszystkie", _pobierz_wszystkie, methods=["GET"], name="pliki-wszystkie")
    aplikacja.add_api_route("/pliki/{klucz}", _pobierz, methods=["GET"], name="pliki-pobierz")
    aplikacja.add_api_route("/pliki/{klucz}/otworz", _otworz, methods=["POST"], name="pliki-otworz")
    aplikacja.add_api_route("/pliki/{klucz}/pokaz", _pokaz, methods=["POST"], name="pliki-pokaz")
    aplikacja.add_api_route("/o-programie/otworz/{miejsce}", _otworz_program, methods=["POST"], name="o-programie-otworz")
