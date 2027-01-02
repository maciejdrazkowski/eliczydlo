"""Odczyty rachunków dla innych modułów. Plik importuje tylko silnik i własne pliki modułu, bez innych modułów."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.bank import baza_rachunek as baza
from eliczydlo.moduly.bank.dane_rachunek import RachunekFirmy, RodzajRachunku
from eliczydlo.silnik.kontekst import Kontekst


def rachunki(k: Kontekst) -> tuple[RachunekFirmy, ...]:
    """Rachunki firmy z podaną walutą, także wycofane. Wycofany rachunek ma dzień wycofania jako `do`."""
    wynik: list[RachunekFirmy] = []
    for w in baza.rachunki_firmy(k.conn):
        waluta = w[7]
        if waluta is None:
            continue
        rodzaj = RodzajRachunku.INNY if w[8] is None else RodzajRachunku(w[8])
        koniec = w[13] if w[13] is not None else w[14]
        wynik.append(
            RachunekFirmy(
                id=w[0],
                numer=w[5],
                waluta=waluta,
                nazwa=w[3],
                rodzaj=rodzaj,
                od=None if w[12] is None else date.fromisoformat(w[12]),
                do=None if koniec is None else date.fromisoformat(koniec),
            )
        )
    return tuple(wynik)
