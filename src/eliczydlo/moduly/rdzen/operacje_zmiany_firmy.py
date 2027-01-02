"""Operacje zmian danych firmy: lista zmian z wycofaniem ostatniej zmiany i jej podgląd."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_zmiany_firmy
from eliczydlo.moduly.rdzen.dane_firma import ZmianaDanych
from eliczydlo.moduly.rdzen.dane_zmiany_firmy import (
    ListaZmian,
    PodgladWycofania,
    PokazZmiany,
    WycofajZmiane,
    WycofanaZmiana,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_ZMIANY: tuple[tuple[ZmianaDanych, str], ...] = (
    (ZmianaDanych.NAZWA_FIRMY, "Nazwa firmy"),
    (ZmianaDanych.ADRES, "Adres"),
    (ZmianaDanych.KONTAKT, "Kontakt"),
    (ZmianaDanych.PKD, "PKD"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZmianyFirmy = (
    Operacja[PokazZmiany, ListaZmian, Never, Never]
    | Operacja[WycofajZmiane, WycofanaZmiana, Never, PodgladWycofania]
)

OPERACJE_ZMIANY_FIRMY: tuple[OperacjaZmianyFirmy, ...] = (
    Operacja(
        klucz="rdzen.firma_zmiany",
        nazwa="Zmiany w firmie",
        opis="Zmiany danych firmy od najnowszej: co, od kiedy, gdzie zgłosić i termin. Ostatnią zmianę można wycofać.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZmiany,
        wykonaj=usluga_zmiany_firmy.zmiany_firmy,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("zmiana", "Co", nazwy=_NAZWY_ZMIANY),
                KolumnaWyniku("od", "Od kiedy"),
                KolumnaWyniku("gdzie", "Gdzie zgłosić"),
                KolumnaWyniku("zdanie", "Termin"),
            ),
            pusto="Nie ma jeszcze zapisanych zmian.",
            czynnosci=(
                CzynnoscWiersza(
                    "rdzen.firma_zmiane_wycofaj",
                    (("zmiana_id", "id"),),
                    lambda wiersz: "" if wiersz.ostatnia else "Po tej zmianie zapisano już następną.",
                ),
            ),
        ),
    ),
    Operacja(
        klucz="rdzen.firma_zmiane_wycofaj",
        nazwa="Wycofaj zmianę danych firmy",
        opis="Wycofuje ostatnią zmianę danych firmy i przywraca wartość sprzed zmiany.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajZmiane,
        wykonaj=usluga_zmiany_firmy.wycofaj_zmiane,
        pola=(
            PoleWejscia("zmiana_id", "Numer zmiany"),
            PoleWejscia("powod", "Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: f"Przywrócono: {wynik.wroci}."),
        cofniecie="Zapisz zmianę jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_zmiany_firmy.podglad_wycofaj_zmiane,
            pytanie=lambda p: f"Wycofać zmianę od {p.od:%d.%m.%Y}? Jest: {p.jest}. Wróci: {p.wroci}.",
            dane=(KolumnaWyniku("jest", "Jest"), KolumnaWyniku("wroci", "Wróci")),
            przycisk="Wycofaj zmianę",
        ),
    ),
)
