"""Operacje oznaczeń OSS i IOSS: lista pozycji za okres i zmiana oznaczenia z potwierdzeniem. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.faktury import usluga_oss as usluga
from eliczydlo.moduly.faktury.dane_oss import (
    ListaOss,
    PodgladOss,
    PokazPozycjeOss,
    PozycjaOss,
    RodzajOss,
    WynikOss,
    ZmienOss,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

EKRAN_OSS = "/faktury/oss"
_NAZWY_RODZAJU = tuple((rodzaj, usluga.nazwa_rodzaju(rodzaj)) for rodzaj in RodzajOss)


def _zdanie(w: WynikOss) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOss = (
    Operacja[PokazPozycjeOss, ListaOss, PozycjaOss, Never]
    | Operacja[ZmienOss, WynikOss, Never, PodgladOss]
)

OPERACJE: tuple[OperacjaOss, ...] = (
    Operacja(
        klucz="faktury.oss_pozycje",
        nazwa="Oznaczenia OSS na pozycjach",
        opis="Pozycje sprzedaży z okresu i ich oznaczenie OSS, IOSS albo brak oznaczenia",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPozycjeOss,
        wykonaj=usluga.pozycje_oss,
        pola=(
            PoleWejscia(nazwa="okres", etykieta="Okres: miesiąc RRRR-MM, rok RRRR albo zakres dat"),
            PoleWejscia(nazwa="tylko_bez_oznaczenia", etykieta="Tylko pozycje bez oznaczenia"),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Nr pozycji"),
                KolumnaWyniku(nazwa="numer", naglowek="Faktura"),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień"),
                KolumnaWyniku(nazwa="kraj", naglowek="Kraj"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Oznaczenie", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="stawka", naglowek="Stawka, %"),
            ),
            panel=(
                KolumnaWyniku(nazwa="nabywca", naglowek="Nabywca"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa pozycji"),
                KolumnaWyniku(nazwa="netto", naglowek="Netto w walucie faktury"),
                KolumnaWyniku(nazwa="waluta", naglowek="Waluta"),
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło stawki"),
            ),
            pusto="Nie ma pozycji sprzedaży w tym okresie.",
        ),
        ekran=EKRAN_OSS,
    ),
    Operacja(
        klucz="faktury.oss_zmien",
        nazwa="Zmień oznaczenie OSS",
        opis="Wpisuje oznaczenie OSS, IOSS albo poza OSS na wybranych pozycjach. Kwoty i faktura się nie zmieniają",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienOss,
        wykonaj=usluga.zmien_oss,
        pola=(
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Pozycje",
                pozycje=(PoleWejscia(nazwa="pozycja_id", etykieta="Nr pozycji"),),
            ),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj oznaczenia", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="stawka", etykieta="Stawka VAT państwa nabywcy, %", nieobowiazkowe=True),
            PoleWejscia(nazwa="zrodlo", etykieta="Skąd pochodzi stawka", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="kraj_wysylki",
                etykieta="Kraj, z którego wysłano towar (tylko WSTO)",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="powod",
                etykieta="Powód zmiany czynnego oznaczenia",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zmien_oss,
            pytanie=lambda _: "Zmienić oznaczenie wybranych pozycji?",
            dane=(),
            przycisk="Zmień oznaczenie",
        ),
        cofniecie="Zmień oznaczenie jeszcze raz.",
        ekran=EKRAN_OSS,
    ),
)
