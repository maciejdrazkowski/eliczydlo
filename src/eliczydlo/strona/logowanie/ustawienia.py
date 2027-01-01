"""Ustawienia logowania: plik `web.db`, klucze z poświadczeń systemu, adres i identyfikator strony z sekcji `[strona]`.

Klucze leżą w poświadczeniach systemu (`LoadCredentialEncrypted=`), a nie w configu, żeby config
można było pokazać administratorowi bez sekretów. Sekcja `[strona]` niesie `baza_kont`, `origin`
i `rp_id` (identyfikator WebAuthn, który musi pasować do domeny).
"""

from __future__ import annotations

import os
import re
import tomllib
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import Request

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.ustawienia import UstawieniaStrony

#: AES-GCM i HMAC wymagają klucza co najmniej 256 bitów.
_MIN_KLUCZ = 32
#: Nazwy poświadczeń systemu z kluczami: 32 bajty zapisane jako 64 znaki szesnastkowe.
POSWIADCZENIE_TOTP = "totp_klucz"
POSWIADCZENIE_SESJI = "sesja_klucz"
_HEX_KLUCZA = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class SekcjaStrona:
    """Sekcja `[strona]` configu serwera. Względna ścieżka bazy liczy się od katalogu configu."""

    baza_kont: Path
    origin: str
    rp_id: str


@dataclass(frozen=True, slots=True)
class UstawieniaLogowania:
    baza_kont: Path
    origin: str
    rp_id: str
    klucz_totp: bytes = field(repr=False)
    klucz_sesji: bytes = field(repr=False)
    zegar: Zegar

    def __post_init__(self) -> None:
        if len(self.klucz_totp) < _MIN_KLUCZ or len(self.klucz_sesji) < _MIN_KLUCZ:
            raise ValueError("Klucze logowania mają co najmniej 32 bajty.")


def czytaj_sekcje_strona(config: Path) -> SekcjaStrona:
    try:
        with config.open("rb") as plik:
            dane = tomllib.load(plik)
    except OSError as blad:
        raise Odmowa(
            kod="konto.config",
            komunikat=f"Nie da się przeczytać configu {config}.",
            co_dalej="Wskaż config serwera, który istnieje i można go czytać.",
        ) from blad
    except tomllib.TOMLDecodeError as blad:
        raise Odmowa(
            kod="konto.config",
            komunikat=f"Config {config} nie jest poprawnym plikiem TOML.",
            co_dalej="Popraw składnię configu serwera albo wskaż inny plik.",
        ) from blad
    strona = dane.get("strona")
    if not isinstance(strona, dict):
        raise Odmowa(
            kod="konto.config",
            komunikat=f"W {config} nie ma sekcji [strona].",
            co_dalej="Wskaż config serwera, w którym jest sekcja [strona].",
        )
    baza = strona.get("baza_kont")
    origin = strona.get("origin")
    rp_id = strona.get("rp_id")
    # Pusty napis przechodzi sprawdzenie typu, a `baza_kont = ""` wskazywałaby sam katalog configu
    if not (
        isinstance(baza, str)
        and baza.strip()
        and isinstance(origin, str)
        and origin.strip()
        and isinstance(rp_id, str)
        and rp_id.strip()
    ):
        raise Odmowa(
            kod="konto.config",
            komunikat="W sekcji [strona] brakuje baza_kont, origin albo rp_id, albo któraś jest pusta.",
            co_dalej="Uzupełnij baza_kont, origin i rp_id w configu serwera.",
        )
    return SekcjaStrona(baza_kont=config.parent / baza, origin=origin, rp_id=rp_id)


def wczytaj_klucz(nazwa: str) -> bytes:
    """Klucz z `$CREDENTIALS_DIRECTORY/<nazwa>`. Brak poświadczenia to odmowa z tym, co zrobić."""
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog:
        raise Odmowa(
            kod="konto.klucz",
            komunikat=f"Brak zmiennej CREDENTIALS_DIRECTORY, więc strona nie dostała klucza {nazwa}.",
            co_dalej=f"Uruchom stronę przez usługę z poświadczeniem LoadCredentialEncrypted={nazwa}.",
        )
    plik = Path(katalog) / nazwa
    try:
        tresc = plik.read_bytes() if plik.is_file() else None
    except OSError as blad:
        # Komunikat podaje nazwę poświadczenia, nigdy jego treści
        raise Odmowa(
            kod="konto.klucz",
            komunikat=f"Nie da się przeczytać poświadczenia {nazwa}.",
            co_dalej=f"Sprawdź, czy usługa strony ma prawo czytać poświadczenie {nazwa}.",
        ) from blad
    if tresc is None:
        raise Odmowa(
            kod="konto.klucz",
            komunikat=f"Brak poświadczenia {plik}.",
            co_dalej=f"Dodaj poświadczenie LoadCredentialEncrypted={nazwa} do usługi strony.",
        )
    tekst = tresc.decode("ascii", errors="replace").strip().lower()
    if not _HEX_KLUCZA.fullmatch(tekst):
        raise Odmowa(
            kod="konto.klucz",
            komunikat=f"Poświadczenie {nazwa} ma mieć 64 znaki szesnastkowe.",
            co_dalej="Wygeneruj klucz na nowo i zapisz go jako 32 bajty szesnastkowo.",
        )
    return bytes.fromhex(tekst)


def czytaj_ustawienia(ust: UstawieniaStrony) -> UstawieniaLogowania:
    """Ustawienia logowania z configu strony i poświadczeń. Logowanie działa tylko z configiem serwera."""
    if ust.config is None:
        raise Odmowa(
            kod="konto.config",
            komunikat="Logowanie potrzebuje configu serwera z sekcją [strona].",
            co_dalej="Uruchom stronę z --config wskazującym config serwera.",
        )
    sekcja = czytaj_sekcje_strona(ust.config)
    return UstawieniaLogowania(
        baza_kont=sekcja.baza_kont,
        origin=sekcja.origin,
        rp_id=sekcja.rp_id,
        klucz_totp=wczytaj_klucz(POSWIADCZENIE_TOTP),
        klucz_sesji=wczytaj_klucz(POSWIADCZENIE_SESJI),
        zegar=ust.zegar,
    )


def otwarta_baza(ust: UstawieniaLogowania) -> AbstractContextManager[konta.Polaczenie]:
    # Otwieranie i zamykanie pliku `web.db` należy do warstwy bazy, a strona zna tylko ścieżkę z ustawień
    return konta.otwarta(ust.baza_kont)


def ustawienia(request: Request) -> UstawieniaLogowania:
    ust = request.app.state.logowanie
    if not isinstance(ust, UstawieniaLogowania):
        raise ValueError("Logowanie nie jest podłączone do aplikacji (podlacz_logowanie).")
    return ust
