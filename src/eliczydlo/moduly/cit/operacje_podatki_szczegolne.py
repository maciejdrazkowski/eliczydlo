"""Operacje podatków szczególnych CIT: przerzucone dochody, transakcje zbycia udziałów, wydatek poza celem i informacja.

Żadnych reguł i SQL: to robi usługa. Formularz przenosi płaskie pola, więc zagnieżdżone polecenia z kontraktu
składa się tu, przed wywołaniem usługi. Pola dataklasy bez wartości domyślnej musi mieć formularz, a zagnieżdżone nie.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.cit import usluga_podatki_szczegolne as usluga
from eliczydlo.moduly.cit.dane_podatki_szczegolne import (
    CofnijKosztPowiazany,
    CofnijZbycieUdzialow,
    DodajKosztPowiazany,
    DodajZbycieUdzialow,
    OdbiorcaKosztow,
    OdnotujInformacjeNieruchomosciowa,
    PokazPrzerzucone,
    PokazZbycia,
    RodzajZbywcy,
    ZapiszStatusNieruchomosciowy,
    ZapiszWydatekPozaCelem,
    ZbycieUdzialow,
    ZdaniePodatku,
    WynikPodatkuSzczegolnego,
)
from eliczydlo.operacje.deklaracja import (
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres

_COFNIECIE_KOSZTU = "Koszt cofniesz na liście kosztów podmiotów powiązanych."
_COFNIECIE_ZBYCIA = "Transakcję cofniesz na liście zbyć udziałów."
_NAZWY_RODZAJU_ZBYWCY = (
    (RodzajZbywcy.PODMIOT, "Podmiot, art. 26aa CIT"),
    (RodzajZbywcy.OSOBA_FIZYCZNA, "Osoba fizyczna, art. 41 ust. 4f PIT"),
)
_COFNIECIE_WYDATKU = "Wydatek cofniesz na liście wydatków poza celem."
_COFNIECIE_STATUSU = "Status cofniesz na ekranie spółki nieruchomościowej."
_COFNIECIE_INFORMACJI = "Złożenie cofniesz w liście złożeń firmy."


@dataclass(frozen=True, slots=True)
class FormularzKosztuPowiazanego:
    rok_od: date
    rok_do: date
    nazwa: str
    koszty: Decimal
    stawka_zagraniczna: Decimal
    zwolniony: bool
    udzial_przychodow_od_podatnika: Decimal | None
    udzial_przekazany: Decimal
    dzialalnosc_w_ue: bool
    raj_lub_bez_wymiany: bool
    podatek_u_zrodla: Decimal


@dataclass(frozen=True, slots=True)
class FormularzZbycia:
    zbywca: str
    rodzaj_zbywcy: RodzajZbywcy
    zbywca_zagraniczny: bool
    dzien: date
    udzial: Decimal
    dochod: Decimal | None
    wartosc_rynkowa: Decimal | None


@dataclass(frozen=True, slots=True)
class FormularzStatusuNieruchomosciowego:
    rok_od: date
    rok_do: date
    spolka_nieruchomosciowa: bool


def _dodaj_koszt(k: Kontekst, f: FormularzKosztuPowiazanego) -> WynikPodatkuSzczegolnego:
    return usluga.dodaj_koszt_powiazany(
        k,
        DodajKosztPowiazany(
            rok=Okres(f.rok_od, f.rok_do),
            odbiorca=OdbiorcaKosztow(
                nazwa=f.nazwa,
                koszty=f.koszty,
                stawka_zagraniczna=f.stawka_zagraniczna,
                zwolniony=f.zwolniony,
                udzial_przychodow_od_podatnika=f.udzial_przychodow_od_podatnika,
                udzial_przekazany=f.udzial_przekazany,
                dzialalnosc_w_ue=f.dzialalnosc_w_ue,
                raj_lub_bez_wymiany=f.raj_lub_bez_wymiany,
            ),
            podatek_u_zrodla=f.podatek_u_zrodla,
        ),
    )


def _dodaj_zbycie(k: Kontekst, f: FormularzZbycia) -> WynikPodatkuSzczegolnego:
    return usluga.dodaj_zbycie_udzialow(
        k,
        DodajZbycieUdzialow(
            zbywca=f.zbywca,
            rodzaj_zbywcy=f.rodzaj_zbywcy,
            zbywca_zagraniczny=f.zbywca_zagraniczny,
            transakcja=ZbycieUdzialow(
                dzien=f.dzien,
                udzial=f.udzial,
                dochod=f.dochod,
                wartosc_rynkowa=f.wartosc_rynkowa,
            ),
        ),
    )


def _zapisz_status(k: Kontekst, f: FormularzStatusuNieruchomosciowego) -> WynikPodatkuSzczegolnego:
    return usluga.zapisz_status_nieruchomosciowy(
        k,
        ZapiszStatusNieruchomosciowy(rok=Okres(f.rok_od, f.rok_do), spolka_nieruchomosciowa=f.spolka_nieruchomosciowa),
    )


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPodatkuSzczegolnego = (
    Operacja[FormularzKosztuPowiazanego, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[CofnijKosztPowiazany, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[FormularzZbycia, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[CofnijZbycieUdzialow, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[PokazZbycia, ZdaniePodatku, Never, Never]
    | Operacja[ZapiszWydatekPozaCelem, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[FormularzStatusuNieruchomosciowego, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[OdnotujInformacjeNieruchomosciowa, WynikPodatkuSzczegolnego, Never, Never]
    | Operacja[PokazPrzerzucone, ZdaniePodatku, Never, Never]
)

OPERACJE_PODATKI_SZCZEGOLNE: tuple[OperacjaPodatkuSzczegolnego, ...] = (
    Operacja(
        klucz="cit.koszt_powiazany_dodaj",
        nazwa="Dodaj koszt na rzecz podmiotu powiązanego",
        opis="Zapisuje koszt na rzecz podmiotu powiązanego z roku i podatek u źródła od niego. Wpływa na podatek od przerzuconych dochodów.",
        skutek=Skutek.ZAPIS,
        polecenie=FormularzKosztuPowiazanego,
        wykonaj=_dodaj_koszt,
        pola=(
            PoleWejscia(nazwa="rok_od", etykieta="Początek roku podatkowego"),
            PoleWejscia(nazwa="rok_do", etykieta="Koniec roku podatkowego"),
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa podmiotu powiązanego"),
            PoleWejscia(nazwa="koszty", etykieta="Koszty na rzecz podmiotu"),
            PoleWejscia(nazwa="stawka_zagraniczna", etykieta="Stawka podatku w państwie podmiotu", podpowiedz="Ułamek, np. 0,1425."),
            PoleWejscia(nazwa="zwolniony", etykieta="Podmiot jest zwolniony z podatku"),
            PoleWejscia(
                nazwa="udzial_przychodow_od_podatnika",
                etykieta="Udział przychodów podmiotu od spółki",
                podpowiedz="Ułamek od 0 do 1. Wymagany dla roku rozpoczętego przed 2027 r.",
            ),
            PoleWejscia(nazwa="udzial_przekazany", etykieta="Udział przychodów przekazany dalej", podpowiedz="Ułamek od 0 do 1."),
            PoleWejscia(nazwa="dzialalnosc_w_ue", etykieta="Istotna działalność w UE albo EOG"),
            PoleWejscia(nazwa="raj_lub_bez_wymiany", etykieta="Państwo rajem podatkowym albo bez wymiany informacji"),
            PoleWejscia(nazwa="podatek_u_zrodla", etykieta="Podatek u źródła od kosztu"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_KOSZTU,
    ),
    Operacja(
        klucz="cit.koszt_powiazany_cofnij",
        nazwa="Cofnij koszt na rzecz podmiotu powiązanego",
        opis="Cofa koszt na rzecz podmiotu powiązanego. Zapis zostaje w bazie, a cofnięcie ma powód.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKosztPowiazany,
        wykonaj=usluga.cofnij_koszt_powiazany,
        pola=(
            PoleWejscia(nazwa="koszt_id", etykieta="Numer kosztu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
    ),
    Operacja(
        klucz="cit.udzialy_zbycie_dodaj",
        nazwa="Dodaj transakcję zbycia udziałów",
        opis="Zapisuje transakcję zbycia udziałów spółki. Wynik pokazuje zaliczkę i termin albo zdanie, że progu nie osiągnięto.",
        skutek=Skutek.ZAPIS,
        polecenie=FormularzZbycia,
        wykonaj=_dodaj_zbycie,
        pola=(
            PoleWejscia(nazwa="zbywca", etykieta="Zbywca"),
            PoleWejscia(nazwa="rodzaj_zbywcy", etykieta="Rodzaj zbywcy", nazwy=_NAZWY_RODZAJU_ZBYWCY),
            PoleWejscia(nazwa="zbywca_zagraniczny", etykieta="Zbywca bez siedziby i zarządu w Polsce", podpowiedz="Podmiot: bez siedziby i zarządu w Polsce. Osoba: bez miejsca zamieszkania w Polsce."),
            PoleWejscia(nazwa="dzien", etykieta="Dzień transakcji"),
            PoleWejscia(nazwa="udzial", etykieta="Udział zbywanych udziałów", podpowiedz="Ułamek od 0 do 1."),
            PoleWejscia(nazwa="dochod", etykieta="Dochód z transakcji", podpowiedz="Zostaw puste, gdy go nie ma."),
            PoleWejscia(
                nazwa="wartosc_rynkowa",
                etykieta="Wartość rynkowa udziałów",
                podpowiedz="Potrzebna, gdy brakuje dochodu.",
            ),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_ZBYCIA,
    ),
    Operacja(
        klucz="cit.udzialy_zbycie_cofnij",
        nazwa="Cofnij transakcję zbycia udziałów",
        opis="Cofa transakcję zbycia udziałów. Zapis zostaje w bazie, a cofnięcie ma powód.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZbycieUdzialow,
        wykonaj=usluga.cofnij_zbycie_udzialow,
        pola=(
            PoleWejscia(nazwa="zbycie_id", etykieta="Numer transakcji"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
    ),
    Operacja(
        klucz="cit.udzialy_zbycie",
        nazwa="Transakcje zbycia udziałów i zaliczki",
        opis="Czynne transakcje zbycia udziałów z zaliczką i terminem każdej z nich.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZbycia,
        wykonaj=usluga.pokaz_zbycia,
        pola=(),
        wynik=WynikKarta(lambda w: w.zdanie),
    ),
    Operacja(
        klucz="cit.poza_celem_zapisz",
        nazwa="Zapisz wydatek poza celem",
        opis="Zapisuje wydatek poza celem i podatek od niego. Termin wypada dwudziestego dnia następnego miesiąca.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWydatekPozaCelem,
        wykonaj=usluga.zapisz_wydatek_poza_celem,
        pola=(
            PoleWejscia(nazwa="opis", etykieta="Opis wydatku"),
            PoleWejscia(nazwa="podatek", etykieta="Podatek od wydatku"),
            PoleWejscia(nazwa="dzien_wydatku", etykieta="Dzień wydatku"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_WYDATKU,
    ),
    Operacja(
        klucz="cit.nieruchomosciowa_zapisz",
        nazwa="Zapisz status spółki nieruchomościowej",
        opis="Zapisuje, czy spółka jest nieruchomościowa w roku. Od tego zależy informacja o wspólnikach.",
        skutek=Skutek.ZAPIS,
        polecenie=FormularzStatusuNieruchomosciowego,
        wykonaj=_zapisz_status,
        pola=(
            PoleWejscia(nazwa="rok_od", etykieta="Początek roku podatkowego"),
            PoleWejscia(nazwa="rok_do", etykieta="Koniec roku podatkowego"),
            PoleWejscia(nazwa="spolka_nieruchomosciowa", etykieta="Spółka jest nieruchomościowa"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_STATUSU,
    ),
    Operacja(
        klucz="cit.informacja_nieruchomosciowa_odnotuj",
        nazwa="Odnotuj złożenie informacji o spółce nieruchomościowej",
        opis="Odnotowuje złożenie informacji o wspólnikach spółki nieruchomościowej. Program nie tworzy pliku informacji.",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujInformacjeNieruchomosciowa,
        wykonaj=usluga.odnotuj_informacje_nieruchomosciowa,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia"),
            PoleWejscia(nazwa="numer", etykieta="Numer potwierdzenia", podpowiedz="Zostaw puste, gdy go nie ma."),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_INFORMACJI,
    ),
    Operacja(
        klucz="cit.przerzucone",
        nazwa="Podatek od przerzuconych dochodów",
        opis="Podatek od przerzuconych dochodów za rok podatkowy z dnia. Kwotę kosztów ogółem podaje się w formularzu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPrzerzucone,
        wykonaj=usluga.przerzucone,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień w roku podatkowym"),
            PoleWejscia(nazwa="koszty_podatkowe_ogolem", etykieta="Koszty podatkowe ogółem"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
    ),
)
