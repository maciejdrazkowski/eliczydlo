"""Operacje sprawdzenia nowej wersji programu: jedno zapytanie do repozytorium wydań, bez zmiany ksiąg."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_wersja
from eliczydlo.moduly.rdzen.dane_wersja import SprawdzWersje, WynikWersji
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, Skutek, WynikKarta

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaWersji = Operacja[SprawdzWersje, WynikWersji, Never, Never]


def _zdanie_wersji(w: WynikWersji) -> str:
    if not w.jest_nowa:
        return f"Nie ma nowszej wersji niż {w.lokalna}."
    return f"Jest nowsza wersja {w.najnowsza}. {w.co_dalej}"


OPERACJE_WERSJI: tuple[OperacjaWersji, ...] = (
    Operacja(
        klucz="rdzen.wersja_sprawdz",
        nazwa="Sprawdź wersję",
        opis="Pyta repozytorium wydań, czy jest nowsza wersja programu. Nic nie zmienia w księgach.",
        skutek=Skutek.SIEC,
        polecenie=SprawdzWersje,
        wykonaj=usluga_wersja.sprawdz_wersje,
        pola=(),
        wynik=WynikKarta(
            _zdanie_wersji,
            pola=(KolumnaWyniku("najnowsza", "Najnowsza wersja"), KolumnaWyniku("adres", "Strona wydania")),
        ),
        cofniecie="Sprawdzenie niczego nie zmienia.",
        menu=Menu("Ustawienia", 80),
    ),
)
