"""Ekran czynności PCC: formularz `pcc.czynnosc_zapisz` z polami wybranego rodzaju.

Zestaw pól bierze się z `pola_rodzaju`, czyli z tej samej funkcji, którą sprawdza zapis, więc formularz i zapis
nie mogą się rozjechać. Strona tylko odkłada pola spoza zestawu. Zmiana rodzaju bez JavaScriptu idzie przyciskiem
„Pokaż pola tej czynności”, który wysyła formularz na przeliczenie bez zapisu.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from eliczydlo.moduly.pcc.dane import Rodzaj
from eliczydlo.moduly.pcc.usluga import pola_rodzaju
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Formularz, Sekcja

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "pcc.czynnosc_zapisz"
# Dzień i kwota są przy każdym rodzaju, a rodzaj wybiera resztę
POLA_WSPOLNE = frozenset({"rodzaj", "dzien", "wartosc"})


def pola_widoczne(rodzaj: Rodzaj | None) -> frozenset[str]:
    # Przed wyborem rodzaju widać tylko pola wspólne, bo żaden rodzaj jeszcze nie dotyczy pozostałych
    if rodzaj is None:
        return POLA_WSPOLNE
    return POLA_WSPOLNE | pola_rodzaju(rodzaj)


def _rodzaj(tekst: str) -> Rodzaj | None:
    return Rodzaj[tekst] if tekst in Rodzaj.__members__ else None


def przytnij(formularz: Formularz, widoczne: frozenset[str]) -> Formularz:
    # Pole rodzaju odświeża formularz przy zmianie, więc zmiana rodzaju od razu pokazuje jego pola
    czesci: list[Sekcja] = []
    for czesc in formularz.czesci:
        if not isinstance(czesc, Sekcja):
            raise ValueError("Ekran czynności PCC nie ma tabel pól, więc nie wie, jak je przyciąć.")
        pola = tuple(
            dataclasses.replace(pole, odswieza=True) if pole.klucz == "rodzaj" else pole
            for pole in czesc.pola
            if pole.klucz in widoczne
        )
        if pola:
            czesci.append(dataclasses.replace(czesc, pola=pola))
    return dataclasses.replace(formularz, czesci=tuple(czesci))


def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    rodzaj = _rodzaj(dict(stan.wartosci).get("rodzaj", ""))
    formularz = przytnij(formularz, pola_widoczne(rodzaj))
    formularz = dataclasses.replace(formularz, przelicz_etykieta="Pokaż pola tej czynności")
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(adres="/pcc/czynnosc", nazwa="Czynność PCC", operacje=(OPERACJA,), widok=widok)
