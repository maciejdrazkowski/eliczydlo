"""Strona Więcej: grupy działów spoza paska, stan danych, motyw i zamknięcie programu.

Strona niczego nie liczy. Grupy idą z ramy, a motyw jest odsyłaczem do operacji programu, więc przycisk
ma drogę do tego, co robi. Zakończenie programu to czynność z ramy, którą strona tylko wskazuje.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI, Request
from starlette.responses import Response

from eliczydlo import __version__
from eliczydlo.moduly.rdzen.operacje import NAZWY_MOTYWU
from eliczydlo.operacje.srodowisko import Srodowisko, sesja
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.strona.firmy import dostep
from eliczydlo.strona.menu import adres_operacji
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc
from eliczydlo.strona.ustawienia import Tryb, ustawienia_z_zadania
from eliczydlo.strona.widok import Czynnosc, Komunikat, Rama

MOTYW_KLUCZ = "rdzen.motyw_ustaw"
# Etykiety motywu z rejestru, kluczowane tym, co trzyma okno.toml
_NAZWY_MOTYWU = {motyw.value: nazwa for motyw, nazwa in NAZWY_MOTYWU}


@dataclass(frozen=True, slots=True)
class EkranWiecej:
    komunikat: Komunikat | None = None  # szablon bazowy czyta `e.komunikat`
    wersja: str = ""
    # Motyw i jego czynność są puste, gdy motyw nie zmienia się w tym trybie: na serwerze i w kopii
    motyw: str = ""
    zmien_motyw: Czynnosc | None = None


def podlacz_wiecej(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/wiecej", _wiecej, methods=["GET"], name="wiecej")


def _wiecej(request: Request) -> Response:
    ust = ustawienia_z_zadania(request)
    # Bez firmy w sesji nie ma grup do pokazania, ale wersja, motyw i zamknięcie zostają
    rama = _rama_firmy(request) if tozsamosc(request).firma_id else zbuduj_rame(request, ust, None)
    lokalnie = ust.tryb is Tryb.LOKALNY
    e = EkranWiecej(
        wersja=__version__,
        motyw=_NAZWY_MOTYWU[rama.motyw] if lokalnie else "",
        zmien_motyw=Czynnosc("Zmień motyw", adres_operacji(MOTYW_KLUCZ)) if lokalnie else None,
    )
    return renderuj("wiecej.html", 200, rama, csrf_tokenu(request), e)


def _rama_firmy(request: Request) -> Rama:
    # Grupy zależą od tego, co firma prowadzi, więc ramę liczy się z kontekstu firmy jak na każdym ekranie
    sr: object = request.app.state.srodowisko
    if not isinstance(sr, Srodowisko):
        raise ValueError("Fabryka strony nie zapisała środowiska w app.state.srodowisko.")
    d = dostep(request)
    wykonawca = Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA)
    with sesja(sr, d.config, wykonawca, tylko_odczyt=True) as k:
        return zbuduj_rame(request, ustawienia_z_zadania(request), k)
