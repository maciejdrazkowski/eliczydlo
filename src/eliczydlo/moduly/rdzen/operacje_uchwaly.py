"""Operacje uchwał wspólników: zapis, cofnięcie i lista uchwał w rejestrze spółki z o.o. Żadnych reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_uchwaly as usluga
from eliczydlo.moduly.rdzen.dane_uchwaly import (
    CofnijUchwale,
    FormaProtokolu,
    ListaUchwal,
    PodgladUchwaly,
    PokazUchwaly,
    RodzajUchwaly,
    TrybUchwaly,
    Uchwala,
    WierszUchwaly,
    ZapiszUchwale,
)
from eliczydlo.moduly.rdzen.usluga_spolka import dostepnosc
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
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
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_RODZAJU: tuple[tuple[RodzajUchwaly, str], ...] = (
    (RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA, "Zatwierdzenie sprawozdania"),
    (RodzajUchwaly.ABSOLUTORIUM, "Absolutorium"),
    (RodzajUchwaly.PODZIAL_ZYSKU, "Podział zysku"),
    (RodzajUchwaly.POKRYCIE_STRATY, "Pokrycie straty"),
    (RodzajUchwaly.DOPLATY, "Dopłaty"),
    (RodzajUchwaly.ZWROT_DOPLAT, "Zwrot dopłat"),
    (RodzajUchwaly.PODWYZSZENIE_KAPITALU, "Podwyższenie kapitału"),
    (RodzajUchwaly.OBNIZENIE_KAPITALU, "Obniżenie kapitału"),
    (RodzajUchwaly.UMORZENIE_UDZIALOW, "Umorzenie udziałów"),
    (RodzajUchwaly.ZMIANA_UMOWY, "Zmiana umowy"),
    (RodzajUchwaly.ISTOTNA_ZMIANA_PRZEDMIOTU, "Istotna zmiana przedmiotu działalności"),
    (RodzajUchwaly.ZBYCIE_PRZEDSIEBIORSTWA, "Zbycie przedsiębiorstwa"),
    (RodzajUchwaly.ROZWIAZANIE_SPOLKI, "Rozwiązanie spółki"),
    (RodzajUchwaly.DALSZE_ISTNIENIE, "Dalsze istnienie spółki"),
    (RodzajUchwaly.PELNOMOCNIK_DO_UMOWY_Z_ZARZADEM, "Pełnomocnik do umowy z zarządem"),
    (RodzajUchwaly.NABYCIE_ART_229, "Nabycie udziałów z art. 229"),
    (RodzajUchwaly.ZGODA_ART_230, "Zgoda z art. 230"),
    (RodzajUchwaly.POWOLANIE_ZARZADU, "Powołanie zarządu"),
    (RodzajUchwaly.ODWOLANIE_ZARZADU, "Odwołanie zarządu"),
    (RodzajUchwaly.BEZ_ZGROMADZENIA_ZAWIESZENIE, "Uchwała bez zgromadzenia przy zawieszonej działalności"),
    (RodzajUchwaly.INNA, "Inna uchwała"),
)

_NAZWY_TRYBU: tuple[tuple[TrybUchwaly, str], ...] = (
    (TrybUchwaly.ZGROMADZENIE, "Zgromadzenie wspólników"),
    (TrybUchwaly.PISEMNA_ZGODA, "Pisemna zgoda wszystkich wspólników"),
    (TrybUchwaly.GLOSOWANIE_PISEMNE, "Głosowanie pisemne"),
    (TrybUchwaly.WZORZEC_S24, "Wzorzec uchwały w systemie S24"),
)

_NAZWY_FORMY: tuple[tuple[FormaProtokolu, str], ...] = (
    (FormaProtokolu.ZWYKLA, "Zwykła"),
    (FormaProtokolu.NOTARIALNA, "Akt notarialny"),
    (FormaProtokolu.WZORZEC, "Wzorzec poświadczony"),
)

_NAZWA_RODZAJU: dict[RodzajUchwaly, str] = dict(_NAZWY_RODZAJU)

type OperacjaUchwaly = (
    Operacja[PokazUchwaly, ListaUchwal, WierszUchwaly, Never]
    | Operacja[ZapiszUchwale, Uchwala, Never, Never]
    | Operacja[CofnijUchwale, Uchwala, Never, PodgladUchwaly]
)


def _rok_biezacy(k: Kontekst) -> str:
    return str(k.zegar.dzis().year)


def _bez_blokady(_: WierszUchwaly) -> str:
    return ""


def _zdanie_zapisu(w: Uchwala) -> str:
    wynik = "podjęta" if w.podjeta else "niepodjęta"
    zdanie = f"Uchwała z dnia {w.dzien:%d.%m.%Y} jest {wynik}."
    if w.rodzaj is RodzajUchwaly.ZATWIERDZENIE_SPRAWOZDANIA:
        return f"{zdanie} {usluga.UWAGA_ZATWIERDZENIA}"
    return zdanie


def _zdanie_cofniecia(_w: Uchwala) -> str:
    return "Uchwałę cofnięto."


def _pytanie_cofniecia(p: PodgladUchwaly) -> str:
    return f"Cofnąć uchwałę: {_NAZWA_RODZAJU[p.rodzaj]} z {p.dzien:%d.%m.%Y}?"


OPERACJE_UCHWAL: tuple[OperacjaUchwaly, ...] = (
    Operacja(
        klucz="rdzen.uchwaly",
        nazwa="Uchwały wspólników",
        opis="Uchwały niecofnięte w wybranym roku, z wynikiem i wpisem do księgi protokołów.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazUchwaly,
        wykonaj=usluga.lista_uchwal,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok", podstaw=_rok_biezacy),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="podjeta", naglowek="Podjęta"),
                KolumnaWyniku(nazwa="wpisano_do_ksiegi", naglowek="Wpisano do księgi", brak="nie wpisano"),
            ),
            pusto="Nie ma uchwał w tym roku.",
            dodaj="rdzen.uchwala_zapisz",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="rdzen.uchwala_cofnij",
                    z_wiersza=(("id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Firma", 70),
    ),
    Operacja(
        klucz="rdzen.uchwala_zapisz",
        nazwa="Uchwała wspólników",
        opis="Uchwała z głosami albo zgodą wspólników. Wynik liczy reguła, a zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszUchwale,
        wykonaj=usluga.zapisz_uchwale,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień uchwały"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj uchwały", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="tryb", etykieta="Tryb podjęcia", nazwy=_NAZWY_TRYBU),
            PoleWejscia(nazwa="forma", etykieta="Forma protokołu", nazwy=_NAZWY_FORMY),
            PoleWejscia(nazwa="tresc", etykieta="Treść uchwały"),
            PoleWejscia(
                nazwa="bilans",
                etykieta="Dzień bilansu, wymagany przy zatwierdzeniu i bez zgromadzenia",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="kwota",
                etykieta="Kwota dla wspólników w złotych z groszami, przy podziale zysku",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="glosy_za", etykieta="Głosy za", nieobowiazkowe=True),
            PoleWejscia(nazwa="glosy_przeciw", etykieta="Głosy przeciw", nieobowiazkowe=True),
            PoleWejscia(nazwa="glosy_wstrzymane", etykieta="Głosy wstrzymane", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="glosy_wylaczone",
                etykieta="Głosy wspólnika, którego odpowiedzialności dotyczy uchwała",
            ),
            PoleWejscia(
                nazwa="wszyscy_zgodzili",
                etykieta="Wszyscy wspólnicy zgodzili się na piśmie",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wszyscy_glosowali",
                etykieta="Wszyscy wspólnicy głosowali, przy wzorcu S24",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zmienia_umowe",
                etykieta="Czy uchwała zmienia umowę spółki?",
                podpowiedz="Odpowiedz nie tylko wtedy, gdy umowa przewiduje to podwyższenie, z najwyższą kwotą i terminem.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zwieksza_swiadczenia", etykieta="Uchwała zwiększa świadczenia wspólników"),
            PoleWejscia(
                nazwa="zgoda_dotyczonych",
                etykieta="Zgoda wspólników, których dotyczy zwiększenie świadczeń",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="strata_art_233", etykieta="Rozwiązanie z powodu straty z art. 233"),
            PoleWejscia(
                nazwa="umowa_licznik",
                etykieta="Większość z umowy: licznik, np. 3 przy 3 na 4",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="umowa_mianownik",
                etykieta="Większość z umowy: mianownik, np. 4 przy 3 na 4",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij uchwałę i zapisz ją ponownie.",
        cofa_operacja=CofaOperacja(
            operacja="rdzen.uchwala_cofnij",
            pole_polecenia="id",
            pole_wyniku="id",
        ),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.uchwala_cofnij",
        nazwa="Cofnij uchwałę",
        opis="Uchwała znika z listy i z sum. Cofnięcie zostaje w dzienniku. Uchwały używanej przez inne zapisy nie cofa się.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijUchwale,
        wykonaj=usluga.cofnij_uchwale,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer uchwały z listy"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Zapisz uchwałę ponownie.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_cofnij_uchwale,
            pytanie=_pytanie_cofniecia,
            dane=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień"),
                KolumnaWyniku(nazwa="podjeta", naglowek="Podjęta"),
            ),
            przycisk="Cofnij uchwałę",
        ),
    ),
)
