"""Ekran „Nowy wpis” KPiR: formularz operacji `kpir.zapisz_wpis`.

Pola bierze się z tej samej operacji, którą wykonuje zapis. Ekran tylko chowa pola, które przy wybranej kolumnie albo
rodzaju dowodu nie mają znaczenia, i odwieża formularz przy zmianie kolumny albo rodzaju dowodu. Co jest wydatkiem
i kiedy pokazać potwierdzenie pracodawcy, liczy `usluga_reczny`, żeby formularz i zapis nie rozjechały się.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from eliczydlo.moduly.kpir import usluga_reczny
from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, RodzajDowodu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Formularz, Sekcja

if TYPE_CHECKING:
    from datetime import date
    from enum import Enum

    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "kpir.zapisz_wpis"
# Pola, po których zmiana odwieża formularz, bo od nich zależy zestaw pozostałych pól.
POLA_ODSWIEZAJACE = frozenset({"kolumna", "rodzaj_dowodu"})


def _wybor[T: Enum](typ: type[T], tekst: str) -> T | None:
    return typ[tekst] if tekst in typ.__members__ else None


def _pokaz_potwierdzenie(k: Kontekst, dzien: date, kolumna: KolumnaKpir | None) -> bool:
    # Bez wiersza listy pytamy zawsze, a przy pustej liście nie pytamy wcale.
    if kolumna not in usluga_reczny.KOLUMNY_PRZYCHODU or not usluga_reczny.czy_liniowy(k, dzien):
        return False
    lista = usluga_reczny.lista_pracodawcow(k, dzien)
    return lista is None or len(lista) > 0


def _przytnij(formularz: Formularz, ukryte: frozenset[str]) -> Formularz:
    czesci: list[Sekcja] = []
    for czesc in formularz.czesci:
        if not isinstance(czesc, Sekcja):
            raise ValueError("Ekran wpisu KPiR nie ma tabel pól, więc nie wie, jak je przyciąć.")
        pola = tuple(
            dataclasses.replace(pole, odswieza=True) if pole.klucz in POLA_ODSWIEZAJACE else pole
            for pole in czesc.pola
            if pole.klucz not in ukryte
        )
        czesci.append(Sekcja(tytul=czesc.tytul, pola=pola))
    return dataclasses.replace(
        formularz, czesci=tuple(czesci), przelicz_etykieta="Pokaż pola tej kolumny i dowodu"
    )


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import EkranOperacji, dzien_formularza, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    wartosci = dict(stan.wartosci)
    dzien = dzien_formularza(k, op, wartosci)
    kolumna = _wybor(KolumnaKpir, wartosci.get("kolumna", ""))
    rodzaj = _wybor(RodzajDowodu, wartosci.get("rodzaj_dowodu", ""))
    ukryte: set[str] = set()
    # Składki właściciela i zbycie są tylko przy wydatkach, a w naturze tylko przy wynagrodzeniach.
    if kolumna not in usluga_reczny.KOLUMNY_WYDATKU:
        ukryte.add("oznaczenie")
    if kolumna is not KolumnaKpir.WYNAGRODZENIA:
        ukryte.add("w_tym_natura")
    if rodzaj is not RodzajDowodu.DOWOD_WEWNETRZNY:
        ukryte.add("kod_dowodu_wewnetrznego")
    if not _pokaz_potwierdzenie(k, dzien, kolumna):
        ukryte.add("potwierdzono_pracodawce")
    formularz = _przytnij(formularz, frozenset(ukryte))
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


EKRAN = Ekran(adres="/ksiega/nowy-wpis", nazwa="Nowy wpis KPiR", operacje=(OPERACJA,), widok=_widok)
