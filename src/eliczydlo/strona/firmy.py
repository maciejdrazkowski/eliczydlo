"""Firma w sesji strony: rejestr podmiotów, zamiana sesji na config i bazę, straż przed bazą.

Rejestr `podmioty.toml` czyta i pisze ta sama funkcja, którą używa stary program, więc zapis
podmienia cały plik naraz. Identyfikator firmy to NIP (`entity_id`), a nie `podmiot.id`, bo
ten w każdej bazie jest równy 1.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.responses import RedirectResponse, Response

from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, zapisz_ostatnia
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.baza.stan_pliku import StanBazy, stan_bazy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, sciezka_starej, stan_firmy
from eliczydlo.strona.kopia import plik_ostatniej_kopii
from eliczydlo.strona.odmowy import strona_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc, zmien_firme
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Komunikat

_NAGLOWEK_REJESTRU = """\
# Rejestr podmiotów znanych programowi eliczydlo.
#
# `config` to ścieżka do config.toml podmiotu. Wszystko pozostałe (baza, eksport,
# katalog sekretów) wynika z tego configu, nie z tego pliku.
"""


@dataclass(frozen=True, slots=True)
class WpisFirmy:
    id: str; nazwa: str; config: Path  # id = NIP z podmioty.toml


@dataclass(frozen=True, slots=True)
class Dostep:
    config: Path; baza: Path; tylko_odczyt: bool; powod: str


class PrzekierowanieFirmy(Exception):
    """Straż firmy odsyła operację na adres firmy, zanim jej baza zostanie otwarta."""

    def __init__(self, adres: str) -> None:
        super().__init__(adres)
        self.adres = adres


def firmy(ust: UstawieniaStrony) -> tuple[WpisFirmy, ...]:
    """Wpisy rejestru. Nie otwiera żadnej bazy, więc lista nie robi kontroli spójności."""
    return _wczytaj(ust.rejestr)


def dopisz_firme(rejestr: Path, wpis: WpisFirmy) -> None:
    """Dopisuje firmę do rejestru. Ten sam NIP ani ten sam config nie mogą wystąpić dwa razy."""
    if not wpis.config.is_absolute():
        raise ValueError("Config firmy w rejestrze musi mieć ścieżkę bezwzględną.")
    istniejace = _wczytaj(rejestr)
    for istniejacy in istniejace:
        if istniejacy.id == wpis.id:
            raise _odmowa_juz_w_rejestrze(f"Firma o NIP {wpis.id} jest już w rejestrze.")
        if istniejacy.config == wpis.config:
            raise _odmowa_juz_w_rejestrze(f"Config {wpis.config} jest już w rejestrze.")
    _zapisz(rejestr, (*istniejace, wpis))


def config_zadania(request: Request) -> Path:
    """Jedyna zamiana firmy z sesji na config. Działa także dla firmy STARA."""
    return _wpis_z_sesji(request).config


def dostep(request: Request) -> Dostep:
    """Config, baza i powód odczytu firmy z sesji.

    Baza to plik nowy tylko dla firmy NOWA, w pozostałych stanach plik stary. Straż firmy
    decyduje przed otwarciem, czy wolno tę bazę otworzyć. W trybie KOPIA baza to plik ostatniej
    kopii, a baza z configu nie jest w ogóle czytana.
    """
    wpis = _wpis_z_sesji(request)
    if _ustawienia(request).tryb is Tryb.KOPIA:
        return Dostep(
            config=wpis.config,
            baza=_kopia_do_odczytu(request),
            tylko_odczyt=True,
            powod="Kopia jest tylko do odczytu.",
        )
    stara = sciezka_starej(wpis.config)
    baza = sciezka_nowej(stara) if stan_firmy(stara) is StanFirmy.NOWA else stara
    return Dostep(config=wpis.config, baza=baza, tylko_odczyt=False, powod="")


def srodowisko_strony(ust: UstawieniaStrony, sr: Srodowisko) -> Srodowisko:
    """Środowisko operacji strony. W trybie KOPIA każda baza to plik ostatniej kopii, więc baza z configu się nie otwiera."""
    if ust.tryb is not Tryb.KOPIA:
        return sr
    plik_okna = ust.rejestr.parent / PLIK_OKNA
    return replace(sr, baza=lambda _config: plik_ostatniej_kopii(plik_okna))


def _kopia_do_odczytu(request: Request) -> Path:
    """Plik ostatniej kopii z katalogu `[okno.kopia]`. Brak kopii to odmowa, nie pusta baza."""
    return plik_ostatniej_kopii(_ustawienia(request).rejestr.parent / PLIK_OKNA)


def configi_do_zadan(ust: UstawieniaStrony) -> tuple[Path, ...]:
    """Configi firm NOWA. Czyta się je przy każdym obiegu zadań, więc nowa firma nie wymaga startu."""
    return tuple(w.config for w in _wczytaj(ust.rejestr) if _stan(w) is StanFirmy.NOWA)


def przekierowanie_firmy(wpis: WpisFirmy) -> str | None:
    """Dokąd straż odsyła firmę przed otwarciem jej bazy, albo `None`, gdy można pracować.

    Stan czyta się z plików, bez `PRAGMA quick_check`. Bazę otwiera się tylko do odczytu
    i tylko dla firmy NOWA, żeby sprawdzić, czy nie czeka na aktualizację.
    """
    stara = sciezka_starej(wpis.config)
    stan = stan_firmy(stara)
    if stan is StanFirmy.STARA:
        return f"/firmy/{wpis.id}/nowe-ksiegi"
    if stan is not StanFirmy.NOWA:
        return f"/firmy/{wpis.id}/awaria"
    return _przekierowanie_bazy(wpis.id, sciezka_nowej(stara))


# Trasy `/op/przeniesienie/...` nie otwierają bazy firmy z sesji, więc straż ich nie pilnuje.
_OPERACJE = "/op/"
_PRZENIESIENIE = "/op/przeniesienie/"
# Kopia sprawdza plik znacznika, a nie bazę, więc przechodzi także przy zaginionej albo braku bazy.
_KOPIA_SPRAWDZ_PLIK = "/op/rdzen/kopia_sprawdz_plik"
_BEZ_BAZY = frozenset({StanFirmy.ZAGUBIONA, StanFirmy.BRAK})


def straz_firmy(request: Request) -> None:
    """Operacja na bazie firmy idzie tylko przy firmie z sesji, której baza jest gotowa do pracy."""
    sciezka = request.url.path
    if not sciezka.startswith(_OPERACJE) or sciezka.startswith(_PRZENIESIENIE):
        return
    if not tozsamosc(request).firma_id:
        raise PrzekierowanieFirmy("/firmy")
    wpis = _wpis_z_sesji(request)
    if sciezka == _KOPIA_SPRAWDZ_PLIK and _stan(wpis) in _BEZ_BAZY:
        return
    if _ustawienia(request).tryb is Tryb.KOPIA:
        # Stan bazy z configu nie dotyczy kopii, więc straż pilnuje tylko, że kopia jest do otwarcia
        dostep(request)
        return
    adres = przekierowanie_firmy(wpis)
    if adres is not None:
        raise PrzekierowanieFirmy(adres)


@dataclass(frozen=True, slots=True)
class WierszFirmy:
    id: str
    nazwa: str
    stan: str


@dataclass(frozen=True, slots=True)
class EkranFirm:
    komunikat: Komunikat | None  # szablon bazowy czyta `e.komunikat`
    wiersze: tuple[WierszFirmy, ...]
    # Adres „Nowa firma”; pusty, gdy trasa pierwszego uruchomienia na tym trybie nie istnieje
    nowa: str = ""


# Opis stanu na liście. Pokazuje tylko to, co mówi stan z plików, bez zgadywania.
_OPIS_STANU: Mapping[StanFirmy, str] = {
    StanFirmy.NOWA: "Księgi w nowym programie.",
    StanFirmy.STARA: "Księgi w starym programie.",
    StanFirmy.ZAGUBIONA: "Brak pliku ksiąg po przełączeniu.",
    StanFirmy.BRAK: "Brak pliku ksiąg.",
}
_OPIS_BEZ_CONFIGU = "Nie udało się odczytać configu firmy."
_OPIS_BRAK_CONFIGU = "Ta firma jest w rejestrze, ale jej configu nie znaleziono."


def podlacz_firmy(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/firmy", _lista_firm, methods=["GET"], name="firmy")
    aplikacja.add_api_route("/firmy/{id}/otworz", wybierz_firme, methods=["POST"], name="firmy-otworz")


def _lista_firm(request: Request) -> Response:
    """Lista firm ze stanem z plików. Nie otwiera żadnej bazy, więc nie robi kontroli spójności."""
    ust = _ustawienia(request)
    wiersze = tuple(WierszFirmy(id=w.id, nazwa=w.nazwa, stan=_opis_stanu(w)) for w in _wczytaj(ust.rejestr))
    ekran = EkranFirm(komunikat=None, wiersze=wiersze, nowa=_adres_nowej_firmy(ust))
    return renderuj("firmy.html", 200, zbuduj_rame(request, ust, None), csrf_tokenu(request), ekran)


def _adres_nowej_firmy(ust: UstawieniaStrony) -> str:
    # Trasa `/pierwsze-uruchomienie` działa tylko lokalnie (`podlacz_start`), więc na serwerze i w kopii odnośnika nie ma
    return "/pierwsze-uruchomienie#droga-nowa" if ust.tryb is Tryb.LOKALNY else ""


def _opis_stanu(wpis: WpisFirmy) -> str:
    # Config usunięty albo nieczytelny nie może przewrócić listy, bo firma dalej jest w rejestrze
    if not wpis.config.is_file():
        return _OPIS_BRAK_CONFIGU
    try:
        stan = _stan(wpis)
    except (OSError, ValueError):
        return _OPIS_BEZ_CONFIGU
    return _OPIS_STANU[stan]


async def wybierz_firme(request: Request, id: str) -> Response:
    """Wiąże sesję z firmą i odsyła tam, dokąd kieruje straż. Firma spoza rejestru to 409."""
    ust = _ustawienia(request)
    wpis = next((w for w in _wczytaj(ust.rejestr) if w.id == id), None)
    if wpis is None:
        opis = _odmowa_spoza_rejestru().opis()
        return strona_odmowy(request, opis, 409)
    # Ostatnia firma idzie do okno.toml przed zmianą sesji, więc przy błędzie pliku sesja zostaje bez zmian
    try:
        zapisz_ostatnia(ust.rejestr.parent / PLIK_OKNA, wpis.id)
    except BladOkna as blad:
        raise Odmowa(
            kod="strona.okno_nieczytelne",
            komunikat=f"Nie da się zapisać ostatniej firmy w okno.toml: {blad}",
            co_dalej="Popraw albo usuń plik okno.toml.",
        ) from None
    zmien_firme(request, wpis.id)
    if _ustawienia(request).tryb is Tryb.KOPIA:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(przekierowanie_firmy(wpis) or "/", status_code=303)


def _ustawienia(request: Request) -> UstawieniaStrony:
    ust: object = request.app.state.ustawienia
    if not isinstance(ust, UstawieniaStrony):
        raise ValueError("Fabryka strony nie zapisała UstawieniaStrony w app.state.ustawienia.")
    return ust


def _wpis_z_sesji(request: Request) -> WpisFirmy:
    firma_id = tozsamosc(request).firma_id
    for wpis in _wczytaj(_ustawienia(request).rejestr):
        if wpis.id == firma_id:
            return wpis
    raise _odmowa_spoza_rejestru()


def _stan(wpis: WpisFirmy) -> StanFirmy:
    return stan_firmy(sciezka_starej(wpis.config))


def _przekierowanie_bazy(firma_id: str, baza: Path) -> str | None:
    awaria = f"/firmy/{firma_id}/awaria"
    if not baza.is_file():
        return awaria
    stan = stan_bazy(baza)
    if stan is StanBazy.AWARIA:
        return awaria
    return f"/firmy/{firma_id}/nowe-ksiegi" if stan is StanBazy.DO_AKTUALIZACJI else None


def _odmowa_spoza_rejestru() -> Odmowa:
    return Odmowa(
        kod="strona.firma_spoza_rejestru",
        komunikat="Firma z sesji nie jest w rejestrze firm.",
        co_dalej="Wybierz firmę z listy firm.",
    )


def _odmowa_juz_w_rejestrze(komunikat: str) -> Odmowa:
    return Odmowa(
        kod="strona.firma_juz_w_rejestrze",
        komunikat=komunikat,
        co_dalej="Zostaw jeden wpis na firmę albo popraw istniejący.",
    )


def _nieczytelny(rejestr: Path, powod: str) -> Odmowa:
    return Odmowa(
        kod="strona.rejestr_nieczytelny",
        komunikat=f"Nie udało się odczytać rejestru firm {rejestr}: {powod}.",
        co_dalej=f"Popraw albo usuń plik {rejestr}. Pusta lista firm nie zastąpi go.",
    )


def _pole(wpis: Mapping[str, object], pole: str, rejestr: Path) -> str:
    wartosc = wpis.get(pole)
    if not isinstance(wartosc, str) or not wartosc:
        raise _nieczytelny(rejestr, f"wpis nie ma tekstowego pola {pole}")
    return wartosc


def _wczytaj(rejestr: Path) -> tuple[WpisFirmy, ...]:
    """Wpisy rejestru. Brak pliku to pusty rejestr, uszkodzony plik to odmowa."""
    if not rejestr.is_file():
        return ()
    try:
        with rejestr.open("rb") as plik:
            dane: Mapping[str, object] = tomllib.load(plik)
    except (tomllib.TOMLDecodeError, OSError) as blad:
        raise _nieczytelny(rejestr, str(blad)) from blad
    surowe = dane.get("podmiot", [])
    if not isinstance(surowe, list):
        raise _nieczytelny(rejestr, "[[podmiot]] nie jest tablicą")
    wpisy: list[WpisFirmy] = []
    for pozycja in surowe:
        if not isinstance(pozycja, Mapping):
            raise _nieczytelny(rejestr, "wpis [[podmiot]] nie jest tabelą")
        wpisy.append(
            WpisFirmy(
                id=_pole(pozycja, "entity_id", rejestr),
                nazwa=_pole(pozycja, "nazwa", rejestr),
                config=Path(_pole(pozycja, "config", rejestr)),
            )
        )
    ids = [w.id for w in wpisy]
    if len(set(ids)) != len(ids):
        raise _nieczytelny(rejestr, "ten sam NIP występuje w kilku wpisach")
    return tuple(wpisy)


def _tekst_toml(wartosc: str) -> str:
    # Ukośnik i cudzysłów trzeba uciec, bo ścieżki Windows są pełne ukośników.
    if any(ord(znak) < 0x20 or ord(znak) == 0x7F for znak in wartosc):
        raise Odmowa(
            kod="strona.rejestr_zly_tekst",
            komunikat="Nazwa i ścieżka w rejestrze są jednowierszowe.",
            co_dalej="Usuń znaki sterujące z nazwy firmy.",
        )
    return '"' + wartosc.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _zapisz(rejestr: Path, wpisy: tuple[WpisFirmy, ...]) -> None:
    linie = [_NAGLOWEK_REJESTRU]
    for wpis in wpisy:
        linie.append(
            "\n[[podmiot]]\n"
            f"entity_id = {_tekst_toml(wpis.id)}\n"
            f"nazwa = {_tekst_toml(wpis.nazwa)}\n"
            f"config = {_tekst_toml(str(wpis.config))}\n"
        )
    rejestr.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = rejestr.with_name(rejestr.name + ".tmp")
    tymczasowy.write_bytes("".join(linie).encode("utf-8"))
    # Zamiana nazwy zamiast dopisywania: przerwany zapis nie zgubi firm z rejestru.
    os.replace(tymczasowy, rejestr)
