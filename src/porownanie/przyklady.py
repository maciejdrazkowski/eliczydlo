"""Przykłady jako przypadki porównania. Nie liczy niczego, tylko przekłada kształt."""

from collections.abc import Iterator, Mapping
from datetime import date
from decimal import Decimal

from porownanie.model import Przypadek
from przyklady.format import Przyklad, WartoscDanej, WartoscPrzykladu


def jako_przypadek(p: Przyklad) -> Przypadek:
    """Zamienia przykład na przypadek. Dane spłaszcza kropką, bo porównanie nie zna typów reguły."""
    return Przypadek(
        id=f"przyklad:{p.id}",
        modul=p.id.partition("/")[0],
        na_dzien=p.na_dzien,
        cechy=(
            p.cechy["forma"],
            p.cechy["ksiega"],
            p.cechy["opodatkowanie"],
            p.cechy["vat"],
        ),
        dane=tuple(
            pozycja
            for klucz, wartosc in p.dane.items()
            for pozycja in _splaszcz(klucz, wartosc)
        ),
        brak=p.brak,
        pola=_pola(p),
    )


def _pola(p: Przyklad) -> tuple[str, ...]:
    """Odmowa zastępuje cały wynik, więc porównuje się ją jako jedno pole `*`."""
    if p.oczekiwane.odmowa is not None:
        return ("*",)
    return (
        *(klucz for klucz, _ in p.oczekiwane.kwoty),
        *(klucz for klucz, _ in p.oczekiwane.ustalenia),
    )


def _splaszcz(klucz: str, wartosc: WartoscDanej) -> Iterator[tuple[str, str]]:
    """Tabela dostaje kropkę przed polami, a lista numer od zera, bo pozycje są po kolei i tak je czyta nowy silnik."""
    if isinstance(wartosc, Mapping):
        for pole, w in wartosc.items():
            yield from _splaszcz(f"{klucz}.{pole}", w)
        return
    if isinstance(wartosc, tuple):
        for numer, element in enumerate(wartosc):
            yield from _splaszcz(f"{klucz}.{numer}", element)
        return
    yield klucz, _tekst(wartosc)


def _tekst(wartosc: WartoscPrzykladu) -> str:
    """Bool zapisuje się małymi literami jak w TOML, żeby odczyt po drugiej stronie był jednoznaczny."""
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, Decimal):
        return str(wartosc)
    return wartosc
