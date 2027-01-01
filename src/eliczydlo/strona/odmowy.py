"""Odmowy strony: cała strona `odmowa.html` z komunikatem i tym, co zrobić dalej."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from fastapi import Request
from starlette.responses import Response

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.strona.przeklad import komunikat_z_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu
from eliczydlo.strona.ustawienia import ustawienia_z_zadania
from eliczydlo.strona.widok import Komunikat

# Statusy odmów strony z kontraktu FG. Odmowa bez wpisu to 409, a odmowa z polem formularza to 422.
STATUSY: Mapping[str, int] = {
    "strona.zly_bilet": 403,
    "strona.zly_klucz": 403,
    "strona.zly_host": 421,
    "strona.zly_csrf": 403,
    "strona.sesja_wygasla": 401,
    "strona.tylko_odczyt": 409,
    "strona.brak_pliku": 404,
    "strona.plik_bez_sciezki": 409,
    "strona.plik_poza_danymi": 403,
    "strona.plik_za_duzy": 413,
    "strona.zadanie_za_duze": 413,
    "strona.zly_typ_pliku": 415,
    "strona.firma_spoza_rejestru": 409,
    "strona.kopia_innego_schematu": 409,
    # Firma czeka na moduły, których program nie prowadzi. To stan programu, a nie błąd pola formularza.
    "rdzen.moduly_niegotowe": 409,
}


def status_formularza(odmowy: tuple[OpisOdmowy, ...]) -> int:
    """Jeden status dla odmów wykonanych na formularzu: z polem 422 (podmiana #ekran), bez pola 409 (komunikat, pola zostają)."""
    return 422 if any(opis.pole is not None for opis in odmowy) else 409


def status_odmowy(opis: OpisOdmowy) -> int:
    if opis.kod in STATUSY:
        return STATUSY[opis.kod]
    return status_formularza((opis,))


@dataclass(frozen=True, slots=True)
class EkranOdmowy:
    # Szablon bazowy czyta `e.komunikat`, a odmowa całej strony ma tylko komunikat
    komunikat: Komunikat | None


def strona_odmowy(request: Request, opis: OpisOdmowy, status: int) -> Response:
    rama = zbuduj_rame(request, ustawienia_z_zadania(request), None)
    ekran = EkranOdmowy(komunikat=komunikat_z_odmowy(opis))
    return renderuj("odmowa.html", status, rama, csrf_tokenu(request), ekran)
