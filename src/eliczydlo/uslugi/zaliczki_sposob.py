"""Warstwa usług zaliczek PIT: podstawa zaliczek uproszczonych wpisywana przez człowieka.

Dochód z zeznania rocznego nie jest w programie (zeznanie składa się poza nim), więc
podstawę zaliczek uproszczonych wpisuje podatnik. Zapis idzie przez `uslugi.wejscie.operacja`,
tak samo jak zapis profilu i kurs małego podatnika. Wybór sposobu zaliczek jest częścią
profilu (`uslugi.podatki.zapisz_profil_podatkowy`), a nie tej funkcji.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import zaliczki_sposob as podatki_zaliczki
from eliczydlo.podatki.zaliczki_sposob import PodstawaUproszczona
from eliczydlo.uslugi.wejscie import operacja


def kwota_z_tekstu(tekst: str | None) -> Decimal | None:
    """Kwota wpisana w polu formularza albo w wierszu poleceń.

    Pusty tekst to brak wpisu (`None`). Tekst, którego nie da się przeczytać jako liczby, to
    odmowa, nie zero: zero byłoby kwotą wpisaną za podatnika."""
    if tekst is None or not tekst.strip():
        return None
    try:
        return Decimal(tekst.replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(
            f"Kwota „{tekst}” nie jest liczbą.", kod="uslugi.kwota_nieprawidlowa"
        ) from blad


def zapisz_podstawe_uproszczona(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    dochod_r1: str | None,
    dochod_r2: str | None,
) -> PodstawaUproszczona:
    """Zapisuje dochody z zeznań złożonych w roku `rok - 1` (za `rok - 2`) i w roku `rok - 2` (za `rok - 3`)
    dla zaliczek uproszczonych roku `rok`.

    Kwoty przychodzą jako tekst z formularza albo wiersza poleceń. Bez żadnej z nich nic nie zostaje
    zapisane, a ujemna albo nieczytelna kwota odmawia przed zapisem."""
    r1 = kwota_z_tekstu(dochod_r1)
    r2 = kwota_z_tekstu(dochod_r2)
    with operacja(conn, kontekst):
        return podatki_zaliczki.zapisz_podstawe(conn, rok=rok, dochod_r1=r1, dochod_r2=r2)


def podstawa_uproszczona(conn: sqlite3.Connection, *, rok: int) -> PodstawaUproszczona | None:
    """Wpisana podstawa zaliczek uproszczonych roku `rok` albo `None`. Czysty odczyt."""
    return podatki_zaliczki.podstawa(conn, rok)


def zdanie_podstawy(podstawa: PodstawaUproszczona | None, rok: int) -> str:
    """Odczyt podstawy zdaniem: ta sama treść w oknie i na stronie. Brak dochodu to nazwany brak wpisu, a nie zero."""
    if podstawa is None:
        return f"Nie ma wpisanej podstawy za {rok} r. Zaliczki uproszczone bez niej nie liczą się."
    return (
        f"Podstawa za {podstawa.rok_podatkowy} r.: dochód z zeznania złożonego w {podstawa.rok_podatkowy - 1} r. "
        f"(za {podstawa.rok_podatkowy - 2} r.) {_kwota_albo_brak(podstawa.dochod_r1)}; "
        f"dochód z zeznania złożonego w {podstawa.rok_podatkowy - 2} r. "
        f"(za {podstawa.rok_podatkowy - 3} r.) {_kwota_albo_brak(podstawa.dochod_r2)}."
    )


def _kwota_albo_brak(kwota: Decimal | None) -> str:
    return "brak wpisu" if kwota is None else f"{kwota} zł"
