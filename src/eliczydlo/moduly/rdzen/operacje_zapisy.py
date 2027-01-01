"""Operacje zapisów rdzenia: lista wpisów firmy i cofnięcie wpisu z listy."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import (
    CofnietyWpis,
    CofnijWpis,
    ListaWpisow,
    PodgladCofniecia,
    PokazWpisy,
    TabelaWpisu,
    Wpis,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_TABEL: tuple[tuple[TabelaWpisu, str], ...] = (
    (TabelaWpisu.OSWIADCZENIE, "Oświadczenie"),
    (TabelaWpisu.KWOTA_WPISANA, "Kwota wpisana"),
    (TabelaWpisu.WPLATA, "Wpłata"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZapisow = (
    Operacja[PokazWpisy, ListaWpisow, Never, Never] | Operacja[CofnijWpis, CofnietyWpis, Never, PodgladCofniecia]
)

OPERACJE_ZAPISY: tuple[OperacjaZapisow, ...] = (
    Operacja(
        klucz="rdzen.wpisy",
        nazwa="Wpisy firmy",
        opis="Oświadczenia, kwoty wpisane i wpłaty firmy zachodzące na wybrany okres.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazWpisy,
        wykonaj=usluga_zapisy.wpisy,
        pola=(
            PoleWejscia("tabela", "Rodzaj wpisu", nazwy=_NAZWY_TABEL),
            PoleWejscia("okres", "Okres"),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("rodzaj", "Rodzaj"),
                KolumnaWyniku("kod", "Kod"),
                KolumnaWyniku("od", "Od"),
                KolumnaWyniku("do", "Do"),
                KolumnaWyniku("wartosc", "Wartość"),
            ),
            pusto="Nie ma jeszcze wpisów.",
            czynnosci=(
                CzynnoscWiersza(
                    "rdzen.wpis_cofnij", (("tabela", "tabela"), ("wpis_id", "id")), lambda _wpis: ""
                ),
            ),
        ),
        menu=Menu("Firma", 80),
    ),
    Operacja(
        klucz="rdzen.wpis_cofnij",
        nazwa="Cofnij wpis",
        opis="Cofa oświadczenie, kwotę wpisaną albo wpłatę wybraną z listy wpisów.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWpis,
        wykonaj=usluga_zapisy.cofnij_wpis,
        pola=(
            PoleWejscia("tabela", "Rodzaj wpisu", nazwy=_NAZWY_TABEL),
            PoleWejscia("wpis_id", "Numer wpisu"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Wpis został cofnięty."),
        cofniecie="Wpisz dane jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_zapisy.podglad_cofniecia_wpisu,
            pytanie=lambda p: f"Cofnąć wpis {p.rodzaj} ({p.okres}) na kwotę {p.wartosc}?",
            dane=(
                KolumnaWyniku("rodzaj", "Rodzaj"),
                KolumnaWyniku("okres", "Okres"),
                KolumnaWyniku("wartosc", "Wartość"),
            ),
            przycisk="Cofnij wpis",
        ),
    ),
)
