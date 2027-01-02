"""Napisy dat i miesięcy na stronie: jedna postać w tabeli, jedna w zdaniu, jedna w nagłówku okresu."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.okres import Okres

# Nazwy w mianowniku, bo tak stoją w nagłówku i w tabeli miesięcy
_MIANOWNIK = (
    "Styczeń",
    "Luty",
    "Marzec",
    "Kwiecień",
    "Maj",
    "Czerwiec",
    "Lipiec",
    "Sierpień",
    "Wrzesień",
    "Październik",
    "Listopad",
    "Grudzień",
)

# Dopełniacz pasuje do dnia w zdaniu, np. „16 listopada 2026”
_DOPELNIACZ = (
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
)


def data_krotka(d: date) -> str:
    # Dwucyfrowy dzień i miesiąc, żeby daty w tabeli układały się w jednej szerokości
    return f"{d.day:02d}.{d.month:02d}.{d.year:04d}"


def data_w_zdaniu(d: date) -> str:
    # Dzień bez zera z przodu, bo w zdaniu tak się pisze datę
    return f"{d.day} {_DOPELNIACZ[d.month - 1]} {d.year}"


def nazwa_miesiaca(o: Okres) -> str:
    return f"{_MIANOWNIK[o.od.month - 1]} {o.od.year}"
