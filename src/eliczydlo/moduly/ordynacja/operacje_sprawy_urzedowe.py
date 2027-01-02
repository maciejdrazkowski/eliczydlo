"""Operacja listy spraw urzędowych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja import usluga_sprawy_urzedowe
from eliczydlo.moduly.ordynacja.dane_sprawy_urzedowe import (
    PokazSprawyUrzedowe,
    SprawaUrzedowa,
    StanSprawy,
    WynikSprawUrzedowych,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, Skutek, WynikLista

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R zostaje Never.
type OperacjaSprawUrzedowych = Operacja[PokazSprawyUrzedowe, WynikSprawUrzedowych, SprawaUrzedowa, Never]

_NAZWY_STANU = (
    (StanSprawy.DO_UZUPELNIENIA, "Do uzupełnienia"),
    (StanSprawy.PO_TERMINIE, "Po terminie"),
    (StanSprawy.OTWARTA, "Otwarta"),
    (StanSprawy.ZAKONCZONA, "Zakończona"),
)

OPERACJE: tuple[OperacjaSprawUrzedowych, ...] = (
    Operacja(
        klucz="ordynacja.sprawy",
        nazwa="Sprawy urzędowe",
        opis="Pisma, kontrole, decyzje, interpretacje, schematy i pełnomocnictwa w jednej liście, z ich stanem i terminem.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSprawyUrzedowe,
        wykonaj=usluga_sprawy_urzedowe.sprawy_urzedowe,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="opis", naglowek="Sprawa"),
                KolumnaWyniku(nazwa="organ", naglowek="Organ", brak=""),
                KolumnaWyniku(nazwa="znak", naglowek="Znak", brak=""),
                KolumnaWyniku(nazwa="stan", naglowek="Stan", nazwy=_NAZWY_STANU),
                KolumnaWyniku(nazwa="termin", naglowek="Termin", brak="bez terminu"),
            ),
            pusto="Nie ma zapisanych spraw.",
        ),
        # Lista ma ręczny ekran z filtrami i panelem, więc menu stoi na ekranie, a nie na operacji.
        ekran="/sprawy",
    ),
)
