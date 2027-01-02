"""Kod QR przelewu: tekst dla banku i obraz PNG dla ekranu.

To format banków, nie przepis, więc bez wyborów i podstaw.
"""

from __future__ import annotations

import io
import re
from decimal import Decimal

import segno

from eliczydlo.moduly.rdzen.dane_qr import DanePrzelewuQr
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.qr_rachunek",
    "rdzen.qr_nazwa",
    "rdzen.qr_tytul",
    "rdzen.qr_znaki",
    "rdzen.qr_kwota",
    "rdzen.qr_limit",
)

# Rekomendacja ZBP 2D v1.0, § 2.3: nazwa odbiorcy i tytuł mają w kodzie stałe limity długości.
DLUGOSC_NAZWY = 20
DLUGOSC_TYTULU = 32
# Kwota idzie w groszach w polu o stałej długości, więc większa kwota nie zmieściłaby się w formacie.
GROSZE_CYFR = 6
KWOTA_MAKSYMALNA = Decimal("10000")
_GROSZE = Decimal("0.01")
# Zestaw znaków z formatu. Kreski pionowej nie ma, bo to separator pól w tekście kodu.
_DOZWOLONE = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ0123456789 ,./\\-@#&*_"
)


def tekst_qr(p: DanePrzelewuQr) -> str:
    """Tekst przelewu w formacie banków. Każde pole jest sprawdzone przed złożeniem tekstu."""
    rachunek = _rachunek(p.rachunek)
    nazwa = _nazwa(p.odbiorca)
    tytul = _tytul(p.tytul)
    grosze = _grosze(p.kwota)
    return f"|PL|{rachunek}|{grosze}|{nazwa}|{tytul}|||"


def obraz_qr(p: DanePrzelewuQr) -> Plik:
    """PNG kodu QR przelewu.

    Korekcja L daje mniejszy kod. UTF-8 z ECI mówi czytnikowi kodowanie, bo nazwy mają polskie litery.
    """
    kod = segno.make(tekst_qr(p), error="l", encoding="utf-8", eci=True)
    bufor = io.BytesIO()
    kod.save(bufor, kind="png", scale=6, border=4)
    return Plik(nazwa="przelew-qr.png", typ_mime="image/png", tresc=bufor.getvalue())


def _rachunek(rachunek: str) -> str:
    cyfry = rachunek.replace(" ", "").replace("-", "").upper()
    if cyfry.startswith("PL"):
        cyfry = cyfry[2:]
    if not re.fullmatch(r"[0-9]{26}", cyfry) or not _suma_kontrolna_ok(cyfry):
        raise Odmowa(
            kod="rdzen.qr_rachunek",
            komunikat="Numer rachunku ma złą długość albo cyfry kontrolne.",
            co_dalej="Przepisz 26 cyfr rachunku.",
            pole="rachunek",
        )
    return cyfry


def _suma_kontrolna_ok(rachunek: str) -> bool:
    # Dwie pierwsze cyfry są cyframi kontrolnymi, więc przenoszą się na koniec. Litery PL to 2521 (MOD 97-10).
    return int(rachunek[2:] + "2521" + rachunek[:2]) % 97 == 1


def _nazwa(odbiorca: str) -> str:
    if not odbiorca.strip():
        raise Odmowa(
            kod="rdzen.qr_nazwa",
            komunikat="Brakuje nazwy odbiorcy.",
            co_dalej="Wpisz nazwę.",
            pole="odbiorca",
        )
    _sprawdz_znaki(odbiorca, "odbiorca")
    slowa = odbiorca.split()
    # Pierwszy wyraz dłuższy niż limit jest ucinany, bo bez niego nazwa byłaby pusta.
    wynik = slowa[0][:DLUGOSC_NAZWY]
    for slowo in slowa[1:]:
        kandydat = f"{wynik} {slowo}"
        if len(kandydat) > DLUGOSC_NAZWY:
            break
        wynik = kandydat
    return wynik


def _tytul(tytul: str) -> str:
    if not tytul.strip() or len(tytul) > DLUGOSC_TYTULU:
        raise Odmowa(
            kod="rdzen.qr_tytul",
            komunikat=f"Tytuł jest pusty albo ma ponad {DLUGOSC_TYTULU} znaki.",
            co_dalej="Skróć albo uzupełnij tytuł.",
            pole="tytul",
        )
    _sprawdz_znaki(tytul, "tytul")
    return tytul


def _sprawdz_znaki(tekst: str, pole: str) -> None:
    if any(znak not in _DOZWOLONE for znak in tekst):
        raise Odmowa(
            kod="rdzen.qr_znaki",
            komunikat="Bank może nie odczytać użytego znaku.",
            co_dalej="Usuń znaki specjalne.",
            pole=pole,
        )


def kwota_w_kodzie(kwota: Decimal) -> bool:
    """Czy kwota da się zapisać w kodzie: dodatnia i mniejsza od limitu pola."""
    return kwota.is_finite() and 0 < kwota < KWOTA_MAKSYMALNA


def _grosze(kwota: Decimal) -> str:
    # Największa kwota 9999,99 mieści się w sześciu cyfrach, a większa nie ma miejsca w polu.
    if kwota.is_finite() and kwota >= KWOTA_MAKSYMALNA:
        raise Odmowa(
            kod="rdzen.qr_limit",
            komunikat="Kwota od 10 000 zł nie mieści się w kodzie QR przelewu.",
            co_dalej="Zapłać bez kodu QR, przepisując dane z karty.",
            pole="kwota",
        )
    if not kwota_w_kodzie(kwota) or kwota != kwota.quantize(_GROSZE):
        raise Odmowa(
            kod="rdzen.qr_kwota",
            komunikat="Kwota musi być większa od zera i mieć najwyżej dwa miejsca po przecinku.",
            co_dalej="Popraw kwotę.",
            pole="kwota",
        )
    return f"{int(kwota * 100):0{GROSZE_CYFR}d}"
