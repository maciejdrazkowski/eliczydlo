"""Usługa numeru REGON: sprawdza numer regułą `rdzen.numer_regon`, bez zapisu do bazy."""

from __future__ import annotations

from eliczydlo.moduly.rdzen import baza_osoby
from eliczydlo.moduly.rdzen.dane_regon import DaneNumeruRegon, RodzajRegon, SprawdzRegon
from eliczydlo.moduly.rdzen.reguly_regon import NUMER_REGON
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def sprawdz_regon(k: Kontekst, p: SprawdzRegon) -> Obliczenie:
    # Jednostka lokalna porównuje się z numerem podmiotu z kartoteki firmy, a brak numeru zostaje brakiem.
    regon_podmiotu = baza_osoby.regon_podmiotu(k.conn) if p.rodzaj is RodzajRegon.JEDNOSTKA_LOKALNA else None
    dane = DaneNumeruRegon(numer=p.numer, rodzaj=p.rodzaj, regon_podmiotu=regon_podmiotu)
    return policz(
        NUMER_REGON,
        dane,
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
