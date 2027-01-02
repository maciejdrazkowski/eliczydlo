"""Operacje dokumentacji cen transferowych: transakcje roku, ich dodanie i cofnięcie, odpowiedzi o grupie i żądaniu.

Żadnych reguł i SQL: operacje wołają usługę i pokazują jej wynik.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_dokumentacja_tp as usluga
from eliczydlo.moduly.cit.dane_dokumentacja_tp import (
    CofnijTransakcjeTp,
    DodajTransakcjeTp,
    ListaTransakcjiTp,
    PokazTransakcjeTp,
    RodzajTransakcji,
    StronaTransakcji,
    TransakcjaTp,
    ZapiszDaneDokumentacjiTp,
    ZapiszZadanieTp,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_RODZAJU = (
    (RodzajTransakcji.TOWAROWA, "Towarowa"),
    (RodzajTransakcji.FINANSOWA, "Finansowa"),
    (RodzajTransakcji.USLUGOWA, "Usługowa"),
    (RodzajTransakcji.INNA, "Inna"),
)
_NAZWY_STRONY = (
    (StronaTransakcji.KOSZTOWA, "Koszt"),
    (StronaTransakcji.PRZYCHODOWA, "Przychód"),
)


def _zdanie_transakcji(w: TransakcjaTp) -> str:
    return f"Zapisano transakcję numer {w.id} na {kwota_tekst(w.wartosc)} zł."


def _zdanie_cofniecia(w: TransakcjaTp) -> str:
    return f"Cofnięto transakcję numer {w.id}. Jej zapis zostaje w dzienniku."


def _zdanie_dokumentacji(w: Obliczenie) -> str:
    if w.ustalenie("lokalna_wymagana").wartosc is True:
        return "Lokalna dokumentacja cen transferowych jest obowiązkowa."
    return "Lokalnej dokumentacji cen transferowych nie ma."


type OperacjaDokumentacjiTp = (
    Operacja[PokazTransakcjeTp, ListaTransakcjiTp, TransakcjaTp, Never]
    | Operacja[DodajTransakcjeTp, TransakcjaTp, Never, Never]
    | Operacja[CofnijTransakcjeTp, TransakcjaTp, Never, Never]
    | Operacja[ZapiszDaneDokumentacjiTp, Obliczenie, Never, Never]
    | Operacja[ZapiszZadanieTp, Obliczenie, Never, Never]
)

OPERACJE_DOKUMENTACJI_TP: tuple[OperacjaDokumentacjiTp, ...] = (
    Operacja(
        klucz="cit.transakcje_tp",
        nazwa="Transakcje do dokumentacji cen transferowych",
        opis="Transakcje z podmiotami powiązanymi i niepowiązanymi w roku, bez cofniętych. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazTransakcjeTp,
        wykonaj=usluga.lista_transakcji_tp,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Początek roku podatkowego"),
            PoleWejscia(nazwa="do", etykieta="Koniec roku podatkowego"),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="strona", naglowek="Strona", nazwy=_NAZWY_STRONY),
                KolumnaWyniku(nazwa="wartosc", naglowek="Wartość, zł"),
                KolumnaWyniku(nazwa="powiazany", naglowek="Powiązany"),
                KolumnaWyniku(nazwa="raj", naglowek="Z kraju z raju", brak="nie wiadomo"),
            ),
            panel=(KolumnaWyniku(nazwa="zwolnienie", naglowek="Zwolniona z dokumentacji"),),
            pusto="Nie ma transakcji do dokumentacji w tym roku.",
        ),
    ),
    Operacja(
        klucz="cit.transakcja_tp_dodaj",
        nazwa="Dodaj transakcję do dokumentacji",
        opis="Transakcja w roku, w walucie przeliczona kursem NBP z dnia przed operacją. Zapis idzie do rejestru.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajTransakcjeTp,
        wykonaj=usluga.dodaj_transakcje_tp,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Początek roku podatkowego"),
            PoleWejscia(nazwa="do", etykieta="Koniec roku podatkowego"),
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa transakcji"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj transakcji", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="strona", etykieta="Strona transakcji", nazwy=_NAZWY_STRONY),
            PoleWejscia(nazwa="kwota", etykieta="Kwota bez VAT w walucie dokumentu"),
            PoleWejscia(nazwa="waluta", etykieta="Kod waluty albo PLN"),
            PoleWejscia(
                nazwa="dzien_operacji",
                etykieta="Dzień operacji",
                podpowiedz="Kurs NBP bierze się z dnia roboczego przed tym dniem.",
            ),
            PoleWejscia(nazwa="powiazany", etykieta="Czy kontrahent jest podmiotem powiązanym"),
            PoleWejscia(
                nazwa="raj",
                etykieta="Czy kontrahent jest z kraju stosującego szkodliwą konkurencję podatkową",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zwolnienie", etykieta="Czy transakcja jest zwolniona z dokumentacji"),
            PoleWejscia(
                nazwa="podstawa_zwolnienia",
                etykieta="Podstawa zwolnienia",
                podpowiedz="Wpisz przepis, gdy transakcja jest zwolniona.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_transakcji),
        cofniecie="Cofnij transakcję na liście.",
    ),
    Operacja(
        klucz="cit.transakcja_tp_cofnij",
        nazwa="Cofnij transakcję z dokumentacji",
        opis="Transakcja znika z listy i z sum, a jej zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijTransakcjeTp,
        wykonaj=usluga.cofnij_transakcje_tp,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer transakcji"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
    ),
    Operacja(
        klucz="cit.dokumentacja_tp_dane",
        nazwa="Odpowiedzi o grupie, wielkości i analizie",
        opis="Grupa kapitałowa, wielkość firmy, przychody grupy i data ostatniej analizy, z podglądem obowiązku.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDaneDokumentacjiTp,
        wykonaj=usluga.zapisz_dane_dokumentacji,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Początek roku podatkowego"),
            PoleWejscia(nazwa="do", etykieta="Koniec roku podatkowego"),
            PoleWejscia(
                nazwa="mikro_lub_maly",
                etykieta="Czy firma jest mikroprzedsiębiorcą albo małym przedsiębiorcą",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="konsolidacja", etykieta="Czy sprawozdanie grupy jest konsolidowane"),
            PoleWejscia(
                nazwa="skonsolidowane_sprawozdanie",
                etykieta="Czy grupa ma skonsolidowane sprawozdanie finansowe",
            ),
            PoleWejscia(
                nazwa="przychody_grupy",
                etykieta="Skonsolidowane przychody grupy w złotych",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dzien_ostatniej_analizy",
                etykieta="Dzień ostatniej analizy porównawczej",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dokumentacji),
    ),
    Operacja(
        klucz="cit.dokumentacja_tp_zadanie",
        nazwa="Żądanie organu o dokumentację",
        opis="Dzień doręczenia żądania organu. Dokumentację przedkłada się w 14 dni od tego dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZadanieTp,
        wykonaj=usluga.zapisz_zadanie_tp,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Początek roku podatkowego"),
            PoleWejscia(nazwa="do", etykieta="Koniec roku podatkowego"),
            PoleWejscia(nazwa="dzien_zadania", etykieta="Dzień doręczenia żądania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dokumentacji),
    ),
)
