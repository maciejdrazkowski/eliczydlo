"""Usługi stawek amortyzacyjnych CIT: cztery reguły liczone tabelą wyboru i szukanie wierszy Wykazu po symbolu KŚT."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneStawkiIndywidualnejCit,
    DaneStawkiWnip,
    DaneStawkiWykazu,
    DaneZmianyStawki,
)
from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import DanePrzyjeciaCit, DaneUlepszeniaCit
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import (
    WYBOR_STAWKA_INDYWIDUALNA,
    WYBOR_STAWKA_WNIP,
    WYBOR_STAWKA_WYKAZU,
    WYBOR_ZMIANA_STAWKI,
)
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import WYBOR_KWALIFIKACJA, WYBOR_ULEPSZENIE, WYBOR_WARTOSC
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.podstawa import Tabela, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


# Każda funkcja dostaje `na_dzien` = ostatni dzień roku podatkowego, w którym składnik wprowadzono albo zmieniono stawkę.
# Rok podatkowy ustala wywołujący z profilu CIT, żeby ta usługa nie zależała od usługi roku.


def stawka_wykazu(k: Kontekst, d: DaneStawkiWykazu, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_WYKAZU, d, na_dzien)


def stawka_indywidualna(k: Kontekst, d: DaneStawkiIndywidualnejCit, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_INDYWIDUALNA, d, na_dzien)


def stawka_wnip(k: Kontekst, d: DaneStawkiWnip, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_WNIP, d, na_dzien)


def zmiana_stawki(k: Kontekst, d: DaneZmianyStawki, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_ZMIANA_STAWKI, d, na_dzien)


def wiersze_wykazu(tabela: Tabela, symbol: str) -> tuple[WierszTabeli, ...]:
    """Wiersze Wykazu dla symbolu KŚT: najdłuższy pasujący przedrostek i wszystkie jego trafienia.

    Wybór jednego wiersza zostawia się użytkownikowi, bo stawka zależy od rodzaju środka, a nie od samego symbolu.
    """
    for dlugosc in range(len(symbol), 0, -1):
        trafienia = tabela.dla_symbolu(symbol[:dlugosc])
        if trafienia:
            return trafienia
    return ()


def wartosc_i_kwalifikacja(k: Kontekst, dane: DanePrzyjeciaCit) -> tuple[Obliczenie, Obliczenie]:
    """Wartość początkowa, a potem kwalifikacja z tą wartością.

    Pole `kwalifikacja.wartosc_poczatkowa` podane przez wołającego jest pomijane, bo wartość liczy się tutaj.
    """
    dzien = dane.kwalifikacja.data_przyjecia
    wartosc = _licz(k, WYBOR_WARTOSC, dane.wartosc, dzien)
    kwalifikacja = replace(dane.kwalifikacja, wartosc_poczatkowa=wartosc.kwota("wartosc_poczatkowa").wartosc)
    return wartosc, _licz(k, WYBOR_KWALIFIKACJA, kwalifikacja, dzien)


def ulepszenie(k: Kontekst, dane: DaneUlepszeniaCit, dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_ULEPSZENIE, dane, dzien)
