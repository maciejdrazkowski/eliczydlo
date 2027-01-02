"""Operacje odczytu zestawień ksiąg: dziennik, karta konta, zestawienie, salda pomocnicze i uzgodnienie.

Żadnych reguł, SQL ani sieci. Odczyt nic nie zapisuje.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_zestawienie import (
    Dziennik,
    FiltrDziennika,
    KartaKonta,
    KsiegaPomocnicza,
    ListaSaldKsiegi,
    PokazDziennik,
    PokazKarteKonta,
    PokazSaldaPomocnicze,
    PokazUzgodnienie,
    PokazZestawienie,
    SaldaKsiegi,
    WierszDziennika,
    WierszKonta,
    WierszZestawienia,
    Zestawienie,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
    WynikPlik,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_FILTRU = (
    (FiltrDziennika.WSZYSTKIE, "Wszystkie dekrety"),
    (FiltrDziennika.STORNOWANE, "Dekrety wystornowane"),
    (FiltrDziennika.BEZ_DOWODU, "Bez dowodu"),
)

_NAZWY_KSIEGI = (
    (KsiegaPomocnicza.SRODKI_TRWALE, "Środki trwałe"),
    (KsiegaPomocnicza.KONTRAHENCI, "Kontrahenci"),
    (KsiegaPomocnicza.PRACOWNICY, "Pracownicy"),
    (KsiegaPomocnicza.SPRZEDAZ, "Sprzedaż"),
    (KsiegaPomocnicza.ZAKUP, "Zakup"),
    (KsiegaPomocnicza.KOSZTY, "Koszty"),
    (KsiegaPomocnicza.KASA, "Kasa"),
    (KsiegaPomocnicza.INNE, "Inne"),
)


def _miesiac_dzis(k: Kontekst) -> str:
    return f"{k.zegar.dzis():%Y-%m}"


def _dzis(k: Kontekst) -> str:
    return k.zegar.dzis().isoformat()


def _karta(k: Kontekst, p: PokazKarteKonta) -> KartaKonta:
    return usluga.karta_konta(k, p.konto, p.okres)


def _zestawienie(k: Kontekst, p: PokazZestawienie) -> Zestawienie:
    return usluga.zestawienie_obrotow_i_sald(k, p.okres, p.bez_zamkniecia)


def _salda(k: Kontekst, p: PokazSaldaPomocnicze) -> ListaSaldKsiegi:
    return ListaSaldKsiegi(wiersze=usluga.salda_pomocnicze(k, p.dzien))


def _uzgodnienie(k: Kontekst, p: PokazUzgodnienie) -> Obliczenie:
    return usluga.uzgodnij(k, p.okres)


def _zdanie_uzgodnienia(obliczenie: Obliczenie) -> str:
    if obliczenie.ustalenie("bezbledne").wartosc is True:
        return "Księgi są zgodne: dziennik, zestawienie i numeracja bez błędów."
    return "Księgi nie są zgodne. Sprawdź, które uzgodnienia nie wyszły."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaZestawien = (
    Operacja[PokazDziennik, Dziennik, WierszDziennika, Never]
    | Operacja[PokazKarteKonta, KartaKonta, WierszKonta, Never]
    | Operacja[PokazKarteKonta, Plik, Never, Never]
    | Operacja[PokazZestawienie, Zestawienie, WierszZestawienia, Never]
    | Operacja[PokazSaldaPomocnicze, ListaSaldKsiegi, SaldaKsiegi, Never]
    | Operacja[PokazUzgodnienie, Obliczenie, Never, Never]
)

_OKRES = PoleWejscia(nazwa="okres", etykieta="Miesiąc albo rok", podstaw=_miesiac_dzis)

OPERACJE: tuple[OperacjaZestawien, ...] = (
    Operacja(
        klucz="ksiegi.dziennik",
        nazwa="Dziennik",
        opis="Zatwierdzone dekrety miesiąca albo roku w kolejności ujęcia, z narastaniem od początku roku obrotowego",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDziennik,
        wykonaj=usluga.dziennik,
        pola=(
            _OKRES,
            PoleWejscia(
                nazwa="filtr",
                etykieta="Które wiersze pokazać",
                nazwy=_NAZWY_FILTRU,
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="numer", naglowek="Nr"),
                KolumnaWyniku(nazwa="data_ujecia", naglowek="Data ujęcia"),
                KolumnaWyniku(nazwa="opis", naglowek="Opis"),
                KolumnaWyniku(nazwa="konto", naglowek="Konto"),
                KolumnaWyniku(nazwa="wn", naglowek="Wn"),
                KolumnaWyniku(nazwa="ma", naglowek="Ma"),
            ),
            pusto="W tym okresie nie ma dekretów.",
        ),
        menu=Menu("Księgi", 30),
    ),
    Operacja(
        klucz="ksiegi.karta_konta",
        nazwa="Karta konta",
        opis="Ruchy jednego konta w okresie z saldem na początku i na końcu okresu",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKarteKonta,
        wykonaj=_karta,
        pola=(PoleWejscia(nazwa="konto", etykieta="Numer konta"), _OKRES),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="numer", naglowek="Nr"),
                KolumnaWyniku(nazwa="data_ujecia", naglowek="Data ujęcia"),
                KolumnaWyniku(nazwa="opis", naglowek="Opis"),
                KolumnaWyniku(nazwa="wn", naglowek="Wn"),
                KolumnaWyniku(nazwa="ma", naglowek="Ma"),
                KolumnaWyniku(nazwa="saldo", naglowek="Saldo"),
            ),
            pusto="Na tym koncie nie ma ruchów w tym okresie.",
        ),
    ),
    Operacja(
        klucz="ksiegi.karta_konta_csv",
        nazwa="Karta konta do CSV",
        opis="Karta konta w pliku CSV z separatorem średnikiem",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKarteKonta,
        wykonaj=usluga.karta_konta_csv,
        pola=(PoleWejscia(nazwa="konto", etykieta="Numer konta"), _OKRES),
        wynik=WynikPlik(limit_bajtow=5_000_000),
    ),
    Operacja(
        klucz="ksiegi.zestawienie",
        nazwa="Zestawienie obrotów i sald",
        opis="Obroty, narastanie i salda kont z saldem otwarcia roku. Domyślnie miesiąc z ramy",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZestawienie,
        wykonaj=_zestawienie,
        pola=(
            _OKRES,
            PoleWejscia(
                nazwa="bez_zamkniecia",
                etykieta="Pokaż bez dekretów zamknięcia roku",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="konto", naglowek="Konto"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"),
                KolumnaWyniku(nazwa="obroty_wn", naglowek="Obroty Wn"),
                KolumnaWyniku(nazwa="obroty_ma", naglowek="Obroty Ma"),
                KolumnaWyniku(nazwa="saldo_wn", naglowek="Saldo Wn"),
                KolumnaWyniku(nazwa="saldo_ma", naglowek="Saldo Ma"),
            ),
            panel=(
                KolumnaWyniku(nazwa="bo_wn", naglowek="Otwarcie Wn"),
                KolumnaWyniku(nazwa="bo_ma", naglowek="Otwarcie Ma"),
                KolumnaWyniku(nazwa="narastajaco_wn", naglowek="Narastająco Wn"),
                KolumnaWyniku(nazwa="narastajaco_ma", naglowek="Narastająco Ma"),
            ),
            pusto="Nie ma kont z ruchem ani saldem.",
        ),
        menu=Menu("Księgi", 50),
    ),
    Operacja(
        klucz="ksiegi.salda_pomocnicze",
        nazwa="Salda ksiąg pomocniczych",
        opis="Salda kont na dzień pogrupowane według syntetyki i księgi pomocniczej. "
        "Szczegóły środków trwałych, płac i faktur są w ich modułach",
        skutek=Skutek.ODCZYT,
        polecenie=PokazSaldaPomocnicze,
        wykonaj=_salda,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień salda", podstaw=_dzis),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="ksiega", naglowek="Księga", nazwy=_NAZWY_KSIEGI),
                KolumnaWyniku(nazwa="syntetyka", naglowek="Konto"),
                KolumnaWyniku(nazwa="suma_wn", naglowek="Wn"),
                KolumnaWyniku(nazwa="suma_ma", naglowek="Ma"),
            ),
            pusto="Na ten dzień nie ma sald pomocniczych.",
        ),
        menu=Menu("Księgi", 60),
    ),
    Operacja(
        klucz="ksiegi.uzgodnienie",
        nazwa="Uzgodnienie ksiąg",
        opis="Czy dziennik, zestawienie, saldo otwarcia i numeracja dekretów zgadzają się w roku",
        skutek=Skutek.ODCZYT,
        polecenie=PokazUzgodnienie,
        wykonaj=_uzgodnienie,
        pola=(_OKRES,),
        wynik=WynikKarta(zdanie=_zdanie_uzgodnienia),
        menu=Menu("Księgi", 70),
    ),
)
