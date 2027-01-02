"""Odpowiedzi formularza CIT. Pola kwotowe idą jako kwoty wpisane, reszta jako oświadczenia rdzenia.

Zapis i odczyt idą przez `rdzen/usluga_zapisy.py`, więc każda zmiana trafia do dziennika. Program nie zgaduje
wartości: pole bez wiersza, które nie dopuszcza `None`, to odmowa z nazwą pola.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from types import NoneType
from typing import get_args, get_type_hints

from eliczydlo.moduly.cit.dane import Temat
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

_POWOD_NOWEJ_ODPOWIEDZI = "Nowa odpowiedź"
# Pole bez odpowiedzi zostaje bez wpisu, więc powód mówi o wycofaniu, a nie o zastąpieniu.
_POWOD_WYCOFANIA = "Odpowiedź wycofana."
_CO_DALEJ_BRAK = "Uzupełnij odpowiedzi w formularzu."


def zapisz_odpowiedzi[D](k: Kontekst, temat: Temat[D], okres: Okres, odpowiedzi: D) -> None:
    """Zapisuje wszystkie pola tematu w jednej transakcji. Czynny wiersz pola cofa się przed zapisem."""
    rodzaj = f"cit.{temat.kod}"
    with transakcja(k.conn):
        for pole, wartosc in _wartosci(temat, odpowiedzi).items():
            if pole in temat.kwoty:
                _zapisz_kwote(k, rodzaj, pole, okres, wartosc)
            else:
                _zapisz_oswiadczenie(k, rodzaj, pole, okres, wartosc)


def odpowiedzi[D](k: Kontekst, temat: Temat[D], okres: Okres) -> D:
    """Składa odpowiedzi w dataklasę. Brak wiersza w polu bez `None` to odmowa, a nie wartość domyślna."""
    rodzaj = f"cit.{temat.kod}"
    wartosci: dict[str, object] = {}
    for pole, (typ, moze_byc_pusty) in _pola(temat).items():
        wartosc = _odczytaj(k, rodzaj, pole, okres, typ, pole in temat.kwoty)
        if wartosc is None and not moze_byc_pusty:
            raise Odmowa(
                kod="cit.brak_odpowiedzi",
                komunikat="Brakuje odpowiedzi potrzebnej do tego formularza.",
                co_dalej=_CO_DALEJ_BRAK,
                pole=pole,
            )
        wartosci[pole] = wartosc
    return temat.typ(**wartosci)


def czesciowe[D](k: Kontekst, temat: Temat[D], okres: Okres) -> dict[str, str | None]:
    """Zapisane wartości tekstem, żeby formularz dało się otworzyć ponownie bez składania dataklasy."""
    rodzaj = f"cit.{temat.kod}"
    wynik: dict[str, str | None] = {}
    for pole in _pola(temat):
        if pole in temat.kwoty:
            kwota = rdzen_zapisy.kwota_wpisana(k, rodzaj, pole, okres)
            wynik[pole] = None if kwota is None else str(kwota)
        else:
            wpis = rdzen_zapisy.oswiadczenie(k, rodzaj, pole, okres)
            wynik[pole] = None if wpis is None else wpis.wartosc
    return wynik


def _pola[D](temat: Temat[D]) -> dict[str, tuple[object, bool]]:
    """Pola dataklasy w kolejności deklaracji: typ bez `| None` i to, czy pole może zostać bez odpowiedzi."""
    wynik: dict[str, tuple[object, bool]] = {}
    for nazwa, typ in get_type_hints(temat.typ).items():
        bez_none = _bez_none(typ)
        wynik[nazwa] = (bez_none, bez_none is not typ)
    return wynik


def _wartosci[D](temat: Temat[D], odpowiedzi: D) -> dict[str, object]:
    return {pole: getattr(odpowiedzi, pole) for pole in _pola(temat)}


def _bez_none(typ: object) -> object:
    czesci = tuple(czesc for czesc in get_args(typ) if czesc is not NoneType)
    if len(czesci) == 1 and len(czesci) < len(get_args(typ)):
        return czesci[0]
    return typ


def _odczytaj(k: Kontekst, rodzaj: str, pole: str, okres: Okres, typ: object, kwota: bool) -> object:
    if kwota:
        return rdzen_zapisy.kwota_wpisana(k, rodzaj, pole, okres)
    wpis = rdzen_zapisy.oswiadczenie(k, rodzaj, pole, okres)
    if wpis is None:
        return None
    return _z_tekstu(typ, wpis.wartosc)


def _zapisz_kwote(k: Kontekst, rodzaj: str, pole: str, okres: Okres, wartosc: object) -> None:
    if wartosc is None:
        _cofnij_kwote(k, rodzaj, pole, okres, _POWOD_WYCOFANIA)
        return
    if not isinstance(wartosc, Decimal):
        raise ValueError(f"Pole {pole} ma być kwotą, a jest {type(wartosc).__name__}. To błąd programu.")
    _cofnij_kwote(k, rodzaj, pole, okres, _POWOD_NOWEJ_ODPOWIEDZI)
    rdzen_zapisy.wpisz_kwote(k, rodzaj, pole, okres, wartosc, "reczne")


def _zapisz_oswiadczenie(k: Kontekst, rodzaj: str, pole: str, okres: Okres, wartosc: object) -> None:
    _cofnij_oswiadczenie(k, rodzaj, pole, okres, _POWOD_WYCOFANIA if wartosc is None else _POWOD_NOWEJ_ODPOWIEDZI)
    if wartosc is not None:
        rdzen_zapisy.zapisz_oswiadczenie(k, rodzaj, pole, okres, _do_tekstu(wartosc), k.zegar.dzis())


def _cofnij_kwote(k: Kontekst, rodzaj: str, pole: str, okres: Okres, powod: str) -> None:
    czynna = next(
        (wpis for wpis in rdzen_zapisy.kwoty_wpisane(k, rodzaj, okres) if wpis.kod == pole and wpis.okres == okres),
        None,
    )
    if czynna is not None:
        rdzen_zapisy.cofnij_kwote(k, czynna.id, powod)


def _cofnij_oswiadczenie(k: Kontekst, rodzaj: str, pole: str, okres: Okres, powod: str) -> None:
    wpis = rdzen_zapisy.oswiadczenie(k, rodzaj, pole, okres)
    if wpis is not None:
        rdzen_zapisy.cofnij_oswiadczenie(k, wpis.id, powod)


def _do_tekstu(wartosc: object) -> str:
    match wartosc:
        case bool():
            return "tak" if wartosc else "nie"
        case Enum():
            return wartosc.name.lower()
        case date():
            return wartosc.isoformat()
        case _:
            return str(wartosc)


def _z_tekstu(typ: object, tekst: str) -> object:
    if typ is bool:
        if tekst not in ("tak", "nie"):
            raise ValueError(f"Oświadczenie tak/nie ma wartość {tekst!r}. To błąd danych.")
        return tekst == "tak"
    if typ is date:
        return date.fromisoformat(tekst)
    if typ is int:
        return int(tekst)
    if typ is Decimal:
        return Decimal(tekst)
    if typ is str:
        return tekst
    if isinstance(typ, type) and issubclass(typ, Enum):
        return typ[tekst.upper()]
    raise ValueError(f"Pola odpowiedzi typu {typ!r} program nie czyta. To błąd programu.")
