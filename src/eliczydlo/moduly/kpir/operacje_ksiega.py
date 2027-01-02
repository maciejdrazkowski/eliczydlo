"""Operacje księgi KPiR: lista wpisów, zamknięcie i otwarcie miesiąca. Bez reguł, SQL i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.kpir import usluga_ksiega
from eliczydlo.moduly.kpir.dane_ksiega import (
    OtworzMiesiac,
    PodgladMiesiaca,
    PokazKsiege,
    SkladnikKwoty,
    WierszListy,
    WynikKsiegi,
    ZamknijMiesiac,
)
from eliczydlo.moduly.kpir.usluga_obowiazek import dostepnosc_ksiegi
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja


def _zamknij(k: Kontekst, p: ZamknijMiesiac) -> int:
    with transakcja(k.conn):
        potwierdzenie.sprawdz(k, usluga_ksiega.podglad_zamknij_miesiac(k, p))
        return usluga_ksiega.zamknij_miesiac_w_transakcji(k, p.miesiac)


def _otworz(k: Kontekst, p: OtworzMiesiac) -> int:
    with transakcja(k.conn):
        potwierdzenie.sprawdz(k, usluga_ksiega.podglad_otworz_miesiac(k, p))
        return usluga_ksiega.otworz_miesiac_w_transakcji(k, p)


_SUMY_MIESIACA: tuple[KolumnaWyniku[PodgladMiesiaca], ...] = (
    KolumnaWyniku("sprzedaz", "Sprzedaż"),
    KolumnaWyniku("pozostale_przychody", "Pozostałe przychody"),
    KolumnaWyniku("razem_przychod", "Razem przychód"),
    KolumnaWyniku("zakup_towarow", "Zakup towarów"),
    KolumnaWyniku("koszty_uboczne", "Koszty uboczne"),
    KolumnaWyniku("wynagrodzenia", "Wynagrodzenia"),
    KolumnaWyniku("pozostale_wydatki", "Pozostałe wydatki"),
    KolumnaWyniku("razem_wydatki", "Razem wydatki"),
    KolumnaWyniku("badania_rozwoj", "Badania i rozwój"),
)

type OperacjaKsiegi = Operacja[PokazKsiege, WynikKsiegi, WierszListy, Never] | Operacja[
    ZamknijMiesiac, int, Never, PodgladMiesiaca
] | Operacja[OtworzMiesiac, int, Never, PodgladMiesiaca]

OPERACJE: tuple[OperacjaKsiegi, ...] = (
    Operacja(
        klucz="kpir.ksiega",
        nazwa="Księga przychodów i rozchodów",
        opis="Wpisy miesiąca albo roku, z narastaniem od stycznia i z wyborem składnika.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKsiege,
        wykonaj=usluga_ksiega.pokaz_ksiege,
        pola=(
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc", nieobowiazkowe=True),
            PoleWejscia(nazwa="rok", etykieta="Rok", nieobowiazkowe=True),
            PoleWejscia(nazwa="narastajaco", etykieta="Narastająco od stycznia", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="skladnik",
                etykieta="Składnik",
                nieobowiazkowe=True,
                nazwy=((SkladnikKwoty.PRZYCHOD, "Przychód"), (SkladnikKwoty.KOSZT, "Koszt")),
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("lp", "Lp."),
                KolumnaWyniku("data", "Data"),
                KolumnaWyniku("opis", "Opis"),
                KolumnaWyniku("przychod", "Przychód"),
                KolumnaWyniku("zakupy", "Zakupy i koszty uboczne"),
                KolumnaWyniku("wydatki", "Wydatki"),
            ),
            pusto="W tym okresie nie ma wpisów.",
            suma=(("przychod", "suma_przychodu"),),
        ),
        menu=Menu("Księga", 10),
    ),
    Operacja(
        klucz="kpir.zamknij_miesiac",
        nazwa="Zamknij miesiąc",
        opis="Zamyka miesiąc KPiR, żeby jego wpisy się nie zmieniły. Pokazuje sumy przed zamknięciem.",
        skutek=Skutek.ZAPIS,
        polecenie=ZamknijMiesiac,
        wykonaj=_zamknij,
        pola=(PoleWejscia(nazwa="miesiac", etykieta="Miesiąc"),),
        dzien=lambda p: p.miesiac.do,
        dostepnosc=dostepnosc_ksiegi,
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_ksiega.podglad_zamknij_miesiac,
            pytanie=lambda p: f"Zamknąć miesiąc {p.miesiac}?",
            dane=(
                KolumnaWyniku("miesiac", "Miesiąc"),
                KolumnaWyniku("suma_kontrolna", "Suma kontrolna"),
                *_SUMY_MIESIACA,
            ),
            przycisk="Zamknij miesiąc",
        ),
        wynik=WynikKarta(lambda w: f"Zamknięto miesiąc. Numer zamknięcia: {w}."),
        cofniecie="Możesz otworzyć miesiąc.",
    ),
    Operacja(
        klucz="kpir.otworz_miesiac",
        nazwa="Otwórz miesiąc",
        opis="Cofa zamknięcie miesiąca, żeby można było w nim poprawić wpisy. Powód trafia do dziennika.",
        skutek=Skutek.ZAPIS,
        polecenie=OtworzMiesiac,
        wykonaj=_otworz,
        pola=(
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc"),
            PoleWejscia(nazwa="powod", etykieta="Powód otwarcia"),
        ),
        dzien=lambda p: p.miesiac.do,
        dostepnosc=dostepnosc_ksiegi,
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_ksiega.podglad_otworz_miesiac,
            pytanie=lambda p: f"Otworzyć miesiąc {p.miesiac}?",
            dane=(KolumnaWyniku("miesiac", "Miesiąc"), *_SUMY_MIESIACA),
            przycisk="Otwórz miesiąc",
        ),
        wynik=WynikKarta(lambda w: f"Otwarto miesiąc. Numer cofnięcia: {w}."),
        cofniecie="Zamknij miesiąc ponownie.",
    ),
)
