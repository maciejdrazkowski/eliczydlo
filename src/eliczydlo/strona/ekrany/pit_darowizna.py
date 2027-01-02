"""Ekran darowizny PIT: formularz `pit.darowizna_dodaj`, w którym pola zależą od rodzaju darowizny.

Krew pokazuje litry, a pozostałe rodzaje kwotę, obdarowanego i kraj. Zestaw pól bierze się z rodzaju wpisanego
w formularzu, a zapis idzie tą samą operacją co CLI. Ekran niczego nie liczy.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from eliczydlo.moduly.pit.dane_odliczenia import RodzajDarowizny
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Formularz, Pole, Sekcja

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "pit.darowizna_dodaj"
# Zmiana rodzaju odwieża formularz, bo od niego zależy, które pola są widoczne.
POLA_ODSWIEZAJACE = frozenset({"rodzaj"})
_WSPOLNE = frozenset({"data", "rodzaj", "wspolnik"})
_KREW = _WSPOLNE | {"litry"}
_POZOSTALE = _WSPOLNE | {"kwota", "obdarowany", "identyfikator", "kraj", "obdarowany_wylaczony", "w_kosztach"}
# Bloki formularza w kolejności na ekranie. Pole operacji spoza mapy to błąd, bo cicho zgubiłoby pole na ekranie.
BLOKI: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Darowizna", ("data", "rodzaj")),
    ("Kwota albo krew", ("kwota", "litry")),
    (
        "Obdarowany",
        ("obdarowany", "identyfikator", "kraj", "obdarowany_wylaczony", "w_kosztach"),
    ),
    ("Wspólnik", ("wspolnik",)),
)


def _widoczne(rodzaj: str) -> frozenset[str]:
    # Wartość pola wyboru to nazwa członka wyliczenia, tak jak w zapisie, więc krew porównuje się po nazwie.
    return _KREW if rodzaj == RodzajDarowizny.KREW.name else _POZOSTALE


def przytnij(formularz: Formularz, widoczne: frozenset[str]) -> Formularz:
    blok_pola = {klucz: tytul for tytul, klucze in BLOKI for klucz in klucze}
    wedlug_bloku: dict[str, list[Pole]] = {tytul: [] for tytul, _ in BLOKI}
    for czesc in formularz.czesci:
        if not isinstance(czesc, Sekcja):
            raise ValueError("Ekran darowizny nie ma tabel pól, więc nie wie, jak je przyciąć.")
        for pole in czesc.pola:
            if pole.klucz not in widoczne:
                continue
            if pole.klucz not in blok_pola:
                raise ValueError(f"Pole {pole.klucz} nie ma bloku na ekranie darowizny.")
            wynik = dataclasses.replace(pole, odswieza=True) if pole.klucz in POLA_ODSWIEZAJACE else pole
            wedlug_bloku[blok_pola[pole.klucz]].append(wynik)
    czesci = tuple(Sekcja(tytul=tytul, pola=tuple(wedlug_bloku[tytul])) for tytul, _ in BLOKI if wedlug_bloku[tytul])
    return dataclasses.replace(formularz, czesci=czesci)


def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    wartosci = dict(stan.wartosci)
    formularz = przytnij(formularz, _widoczne(wartosci.get("rodzaj", "")))
    formularz = dataclasses.replace(formularz, przelicz_etykieta="Pokaż pola tej darowizny")
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(adres="/pit/darowizna", nazwa="Darowizna w PIT", operacje=(OPERACJA,), widok=widok)
