"""Usługi stawek amortyzacyjnych CIT: cztery reguły liczone tabelą wyboru i szukanie wierszy Wykazu po symbolu KŚT."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneStawkiIndywidualnejCit,
    DaneStawkiWnip,
    DaneStawkiWykazu,
    DaneZmianyStawki,
)
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import (
    WYBOR_STAWKA_INDYWIDUALNA,
    WYBOR_STAWKA_WNIP,
    WYBOR_STAWKA_WYKAZU,
    WYBOR_ZMIANA_STAWKI,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.podstawa import Tabela, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def _koniec_roku_wprowadzenia(k: Kontekst, wprowadzono: date) -> date:
    # Składnik wprowadzony w danym roku ma stawkę ustaloną na koniec tego roku podatkowego.
    return usluga_rok.rok_podatkowy(k, wprowadzono).do


def stawka_wykazu(k: Kontekst, d: DaneStawkiWykazu, wprowadzono: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_WYKAZU, d, _koniec_roku_wprowadzenia(k, wprowadzono))


def stawka_indywidualna(k: Kontekst, d: DaneStawkiIndywidualnejCit) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_INDYWIDUALNA, d, _koniec_roku_wprowadzenia(k, d.wprowadzono))


def stawka_wnip(k: Kontekst, d: DaneStawkiWnip, wprowadzono: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_WNIP, d, _koniec_roku_wprowadzenia(k, wprowadzono))


def zmiana_stawki(k: Kontekst, d: DaneZmianyStawki) -> Obliczenie:
    # Zmiana liczy się w roku, w którym ją dokonano, bo od tego roku zależy granica zeznania.
    return _licz(k, WYBOR_ZMIANA_STAWKI, d, _koniec_roku_wprowadzenia(k, d.dzien_zmiany))


def wiersze_wykazu(tabela: Tabela, symbol: str) -> tuple[WierszTabeli, ...]:
    """Wiersze Wykazu dla symbolu KŚT. Szuka najdłuższego przedrostka, który jest symbolem, i oddaje wszystkie jego trafienia.

    Wybór jednego wiersza zostawia się użytkownikowi, bo o stawce decyduje rodzaj środka, a nie sam symbol.
    """
    for dlugosc in range(len(symbol), 0, -1):
        trafienia = tabela.dla_symbolu(symbol[:dlugosc])
        if trafienia:
            return trafienia
    return ()
