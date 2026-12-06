"""Ustawienia strony: sekcja `[web]` config.toml i klucze z poświadczeń.

Moduł nie importuje FastAPI, bo czyta go też wiersz poleceń (`eliczydlo
web konto-zaloz` potrzebuje ścieżki `web.db` i adresu strony do linku).

Wszystko jest wymagane (reguła 5): brak klucza, brak zmiennej
środowiskowej albo brak poświadczenia to odmowa startu z komunikatem, a
nie wartość domyślna. Laptopowy `config.toml` nie ma sekcji `[web]` i
nie musi — okno i zwykłe polecenia CLI jej nie czytają; wymaga jej
dopiero start strony i polecenia `eliczydlo web …`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja

#: Poświadczenia systemd strony (`eliczydlo-web.service`,
#: `LoadCredentialEncrypted=`). Generuje je `deploy/instaluj.sh`: 32
#: losowe bajty zapisane jako 64 znaki szesnastkowe.
POSWIADCZENIE_TOTP = "totp_klucz"
POSWIADCZENIE_SESJI = "sesja_klucz"

_HEX_64 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class UstawieniaKont:
    """Sekcja `[web]`: plik `web.db` i tożsamość strony dla WebAuthn."""

    baza_kont: Path
    #: Identyfikator strony WebAuthn (domena, np. `eliczydlo.kowalski.example`).
    rp_id: str
    #: Pochodzenie strony (`https://eliczydlo.kowalski.example`): sprawdza je
    #: WebAuthn i z niego CLI składa jednorazowy link rejestracji.
    origin: str


def ustawienia_kont(cfg: Konfiguracja) -> UstawieniaKont:
    """`[web] baza_kont`, `rp_id`, `origin` — wszystkie wymagane.

    `baza_kont` względna liczy się od katalogu config.toml (tak jak
    `[sciezki]`). `origin` musi być `https://<host>` bez ścieżki, a host
    równy `rp_id` albo jego poddomeną — inaczej przeglądarka odrzuci
    każdą rejestrację passkey, a dowiedzielibyśmy się o tym dopiero na
    telefonie."""
    sekcja = cfg.dane_surowe.get("web")
    brak = [
        klucz
        for klucz in ("baza_kont", "rp_id", "origin")
        if not isinstance(sekcja, dict) or not isinstance(sekcja.get(klucz), str) or not sekcja[klucz].strip()
    ]
    if brak:
        raise KonfiguracjaError(
            f"{cfg.plik_config} nie ma kluczy [web] " + ", ".join(brak) + ". Strona i polecenia "
            "`eliczydlo web …` ich nie zgadują.\n"
            "CO ZROBIĆ: dopisz (wzór: deploy/config-serwer.toml)\n"
            "  [web]\n"
            '  baza_kont = "dane/web.db"\n'
            '  rp_id = "eliczydlo.kowalski.example"\n'
            '  origin = "https://eliczydlo.kowalski.example"', kod="konfiguracja.web"
        )
    assert isinstance(sekcja, dict)
    rp_id = sekcja["rp_id"].strip()
    origin = sekcja["origin"].strip()
    czesci = urlsplit(origin)
    host = czesci.hostname or ""
    if (
        czesci.scheme != "https"
        or czesci.path not in ("", "/")
        or czesci.query
        or czesci.fragment
        or not (host == rp_id or host.endswith("." + rp_id))
    ):
        raise KonfiguracjaError(
            f"[web] origin = {origin!r} nie pasuje do rp_id = {rp_id!r}: oczekiwane "
            "`https://<host>` bez ścieżki, gdzie host to rp_id albo jego poddomena.", kod="konfiguracja.web"
        )
    baza = Path(sekcja["baza_kont"].strip())
    if not baza.is_absolute():
        baza = cfg.katalog_glowny / baza
    return UstawieniaKont(baza_kont=baza, rp_id=rp_id, origin=origin.rstrip("/"))


def wczytaj_klucz(nazwa: str) -> bytes:
    """32 bajty z poświadczenia systemd `nazwa` (64 znaki szesnastkowe).

    Brak `$CREDENTIALS_DIRECTORY`, brak pliku albo zła długość to odmowa:
    strona bez klucza sesji albo klucza TOTP nie ma czym chronić sesji i
    sekretów drugiego składnika."""
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog:
        raise KonfiguracjaError(
            f"Brak zmiennej CREDENTIALS_DIRECTORY — strona nie dostała poświadczenia {nazwa}.\n"
            "CO ZROBIĆ: uruchom przez `eliczydlo-web.service` "
            f"(`LoadCredentialEncrypted={nazwa}:…`).", kod="konfiguracja.web"
        )
    plik = Path(katalog) / nazwa
    if not plik.is_file():
        raise KonfiguracjaError(f"Brak poświadczenia {plik} (LoadCredentialEncrypted={nazwa}).", kod="konfiguracja.web")
    tekst = plik.read_bytes().decode("ascii", errors="replace").strip().lower()
    if not _HEX_64.fullmatch(tekst):
        raise KonfiguracjaError(
            f"Poświadczenie {nazwa} ma mieć 64 znaki szesnastkowe (32 bajty z deploy/instaluj.sh).", kod="konfiguracja.web"
        )
    return bytes.fromhex(tekst)


def teraz_utc() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class UstawieniaWeb:
    """Wszystko, czego strona potrzebuje do startu. Produkcja buduje je
    `z_srodowiska`; testy podają wprost (klucze, config piaskownicy,
    przesuwany zegar)."""

    cfg: Konfiguracja
    konta: UstawieniaKont
    klucz_totp: bytes = field(repr=False)
    klucz_sesji: bytes = field(repr=False)
    zegar: Callable[[], datetime] = teraz_utc

    def __post_init__(self) -> None:
        for nazwa, klucz in (("klucz_totp", self.klucz_totp), ("klucz_sesji", self.klucz_sesji)):
            if len(klucz) != 32:
                raise KonfiguracjaError(f"{nazwa} ma mieć 32 bajty, ma {len(klucz)}.", kod="konfiguracja.web")

    @classmethod
    def z_srodowiska(cls) -> UstawieniaWeb:
        """Start bez argumentów (`uvicorn --factory`): config z
        `ELICZYDLO_CONFIG`, rejestr z `ELICZYDLO_REJESTR` (oba wymagane —
        bez szukania configu w górę od pakietu), klucze z
        `$CREDENTIALS_DIRECTORY`."""
        from eliczydlo.uslugi import rejestr_podmiotow

        brak = [
            zmienna
            for zmienna in (core_config.ZMIENNA_SRODOWISKOWA_CONFIG, rejestr_podmiotow.ZMIENNA_REJESTR)
            if not os.environ.get(zmienna)
        ]
        if brak:
            raise KonfiguracjaError(
                "Strona nie zgaduje configu ani rejestru podmiotów: brak zmiennych "
                + ", ".join(brak)
                + ". Unit eliczydlo-web.service ustawia je w `Environment=`.", kod="konfiguracja.web"
            )
        cfg = core_config.wczytaj(sciezka_config=os.environ[core_config.ZMIENNA_SRODOWISKOWA_CONFIG])
        return cls(
            cfg=cfg,
            konta=ustawienia_kont(cfg),
            klucz_totp=wczytaj_klucz(POSWIADCZENIE_TOTP),
            klucz_sesji=wczytaj_klucz(POSWIADCZENIE_SESJI),
        )
