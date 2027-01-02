"""Operacje zarządu spółki z o.o.: członkowie, koniec mandatu, dane siedziby, dane na pismach i badanie na żądanie."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen.dane_spolka import WynikRejestru
from eliczydlo.moduly.rdzen.dane_zarzad import (
    CzlonekZarzadu,
    KoniecMandatu,
    ListaZarzadu,
    PokazDanePisma,
    PokazZarzad,
    SprawdzBadanie,
    WycofajCzlonka,
    ZakonczMandat,
    ZapiszCzlonka,
    ZapiszDaneSpolki,
)
from eliczydlo.moduly.rdzen.usluga_spolka import dostepnosc
from eliczydlo.moduly.rdzen.usluga_zarzad import (
    badanie_na_zadanie,
    dane_pisma,
    wycofaj_czlonka,
    zakoncz_mandat,
    zapisz_czlonka,
    zapisz_dane_spolki,
    zarzad,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista

_POWODY = (
    (KoniecMandatu.REZYGNACJA, "Rezygnacja"),
    (KoniecMandatu.ODWOLANIE, "Odwołanie"),
    (KoniecMandatu.SMIERC, "Śmierć"),
)


def _zdanie_czlonka(w: CzlonekZarzadu) -> str:
    koniec = "mandat trwa" if w.mandat_do is None else f"mandat kończy się {w.mandat_do:%d.%m.%Y}"
    zdanie = f"{w.imie} {w.nazwisko}, {w.funkcja}: {koniec}."
    return zdanie if w.uwaga is None else f"{zdanie} {w.uwaga}"


def _zdanie_zapisu_spolki(_w: int) -> str:
    return "Zapisano dane siedziby spółki."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaZarzadu = (
    Operacja[PokazZarzad, ListaZarzadu, Never, Never]
    | Operacja[ZapiszCzlonka, CzlonekZarzadu, Never, Never]
    | Operacja[ZakonczMandat, CzlonekZarzadu, Never, Never]
    | Operacja[WycofajCzlonka, CzlonekZarzadu, Never, Never]
    | Operacja[ZapiszDaneSpolki, int, Never, Never]
    | Operacja[PokazDanePisma, WynikRejestru, Never, Never]
    | Operacja[SprawdzBadanie, WynikRejestru, Never, Never]
)

OPERACJE_ZARZADU: tuple[OperacjaZarzadu, ...] = (
    Operacja(
        klucz="rdzen.zarzad",
        nazwa="Zarząd",
        opis="Członkowie zarządu na dzień: kto reprezentuje spółkę i kiedy kończy się mandat.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZarzad,
        wykonaj=zarzad,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("imie", "Imię"),
                KolumnaWyniku("nazwisko", "Nazwisko"),
                KolumnaWyniku("funkcja", "Funkcja"),
                KolumnaWyniku("reprezentuje", "Reprezentuje"),
                KolumnaWyniku("mandat_do", "Mandat do"),
                KolumnaWyniku("uwaga", "Uwaga"),
            ),
            pusto="Nie ma członków zarządu na ten dzień.",
        ),
        menu=Menu("Firma", 75),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.czlonek_zapisz",
        nazwa="Członek zarządu",
        opis="Osoba w zarządzie, funkcja i daty mandatu. Bez końca mandatu wpis zostaje czynny, aż go zakończysz.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszCzlonka,
        wykonaj=zapisz_czlonka,
        pola=(
            PoleWejscia(nazwa="imie", etykieta="Imię"),
            PoleWejscia(nazwa="nazwisko", etykieta="Nazwisko"),
            PoleWejscia(nazwa="funkcja", etykieta="Funkcja w zarządzie"),
            PoleWejscia(
                nazwa="osoba_id",
                etykieta="Numer osoby z kartoteki, puste gdy osoby nie ma w kartotece",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="powolano", etykieta="Dzień powołania"),
            PoleWejscia(
                nazwa="kadencja_lat",
                etykieta="Kadencja w latach obrotowych, puste gdy bez kadencji dłuższej niż rok",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="umowa_do",
                etykieta="Koniec mandatu wskazany w umowie spółki",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ostatni_rok_do",
                etykieta="Ostatni dzień ostatniego roku kadencji",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wspolna_od",
                etykieta="Początek wspólnej kadencji zarządu",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_czlonka),
        cofniecie="Wycofaj wpis i zapisz go ponownie.",
        dostepnosc=dostepnosc,
        dzien=lambda p: p.powolano,
    ),
    Operacja(
        klucz="rdzen.mandat_zakoncz",
        nazwa="Koniec mandatu",
        opis="Dzień i powód końca mandatu członka zarządu: rezygnacja, odwołanie albo śmierć.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczMandat,
        wykonaj=zakoncz_mandat,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer członka z listy zarządu"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień końca mandatu"),
            PoleWejscia(nazwa="powod", etykieta="Powód końca mandatu", nazwy=_POWODY),
        ),
        wynik=WynikKarta(zdanie=_zdanie_czlonka),
        cofniecie="Wycofaj wpis i zapisz go ponownie.",
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.czlonek_wycofaj",
        nazwa="Wycofaj członka zarządu",
        opis="Wycofuje błędny wpis członka zarządu. Wpis zostaje w kartotece z powodem.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajCzlonka,
        wykonaj=wycofaj_czlonka,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer członka z listy zarządu"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_czlonka),
        cofniecie="Zapisz tę osobę ponownie.",
    ),
    Operacja(
        klucz="rdzen.dane_spolki_zapisz",
        nazwa="Siedziba i sąd spółki",
        opis="Siedziba, sąd i grupa spółek od dnia. Zmiana dotyczy tego dnia i późniejszych, a dane na pismach biorą je stąd.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDaneSpolki,
        wykonaj=zapisz_dane_spolki,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Dzień, od którego obowiązują dane"),
            PoleWejscia(nazwa="siedziba", etykieta="Siedziba spółki"),
            PoleWejscia(nazwa="sad", etykieta="Sąd rejestrowy, puste przed wpisem", nieobowiazkowe=True),
            PoleWejscia(nazwa="wklady_niewniesione", etykieta="Wkłady jeszcze niewniesione przy wzorcu umowy"),
            PoleWejscia(nazwa="grupa_spolek", etykieta="Grupa spółek, puste gdy spółka nie należy", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu_spolki),
        cofniecie="Zapisz poprzednie dane od tego samego dnia.",
        dostepnosc=dostepnosc,
        dzien=lambda p: p.od,
    ),
    Operacja(
        klucz="rdzen.dane_pisma",
        nazwa="Dane na pismach",
        opis="Firma, siedziba, adres, sąd, KRS, NIP i kapitał, jak spółka podaje je na pismach na dzień.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDanePisma,
        wykonaj=dane_pisma,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień pisma"),),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.badanie_na_zadanie",
        nazwa="Badanie na żądanie",
        opis="Czy wspólnicy z podanym nominałem udziałów mogą żądać badania spółki przez sąd.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzBadanie,
        wykonaj=badanie_na_zadanie,
        pola=(
            PoleWejscia(nazwa="nominal_zadajacych", etykieta="Nominał udziałów wspólników żądających, w złotych"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
)
