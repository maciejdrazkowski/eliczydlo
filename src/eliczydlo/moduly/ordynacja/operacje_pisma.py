"""Operacje pism organu: lista, zapis z potwierdzeniem, odpowiedź, dowód, odbiór, załatwienie, wycofanie i zgoda w e-US. Bez reguł i SQL."""

from __future__ import annotations

from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_pisma as usluga
from eliczydlo.moduly.ordynacja.dane_pisma import (
    DowodOdpowiedzi,
    JednostkaTerminu,
    ListaPisma,
    Nadawca,
    OdbierzPismo,
    PodgladPisma,
    PokazPisma,
    SposobOdpowiedzi,
    SposobPisma,
    StanPisma,
    WycofajPismo,
    WycofajZgode,
    ZalatwPismo,
    ZapisanaZgoda,
    ZapiszOdpowiedz,
    ZapiszPismo,
    ZapiszZgode,
)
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

_NAZWY_NADAWCY: tuple[tuple[Enum, str], ...] = (
    (Nadawca.KAS, "Urząd Skarbowy (KAS)"),
    (Nadawca.ZUS, "ZUS"),
    (Nadawca.INNY_ORGAN, "Inny organ"),
)
_NAZWY_SPOSOBU: tuple[tuple[Enum, str], ...] = (
    (SposobPisma.DO_RAK, "Do rąk"),
    (SposobPisma.AWIZO, "Awizo"),
    (SposobPisma.ODMOWA_PRZYJECIA, "Odmowa przyjęcia"),
    (SposobPisma.E_DORECZENIE, "e-Doręczenie"),
    (SposobPisma.E_US, "e-Urząd Skarbowy"),
)
_NAZWY_ODPOWIEDZI: tuple[tuple[Enum, str], ...] = (
    (SposobOdpowiedzi.E_US, "e-Urząd Skarbowy"),
    (SposobOdpowiedzi.E_DORECZENIA, "e-Doręczenia"),
    (SposobOdpowiedzi.POCZTA_POLSKA, "Poczta Polska"),
    (SposobOdpowiedzi.POCZTA_UE, "Poczta z kraju Unii Europejskiej"),
    (SposobOdpowiedzi.POCZTA_POZA_UE, "Poczta spoza Unii Europejskiej"),
    (SposobOdpowiedzi.KONSULAT, "Polski urząd konsularny"),
    (SposobOdpowiedzi.URZAD, "Urząd"),
    (SposobOdpowiedzi.KURIER, "Kurier"),
)
_NAZWY_JEDNOSTKI: tuple[tuple[Enum, str], ...] = (
    (JednostkaTerminu.DNI, "dni"),
    (JednostkaTerminu.MIESIACE, "miesiące"),
)

_KOLUMNY_PISM: tuple[KolumnaWyniku[StanPisma], ...] = (
    KolumnaWyniku(nazwa="organ", naglowek="Organ"),
    KolumnaWyniku(nazwa="znak", naglowek="Znak"),
    KolumnaWyniku(nazwa="doreczono", naglowek="Doręczono"),
    KolumnaWyniku(nazwa="odpowiedz_do", naglowek="Odpowiedz do"),
    KolumnaWyniku(nazwa="w_terminie", naglowek="W terminie"),
    KolumnaWyniku(nazwa="uwaga", naglowek="Uwaga"),
)

_KOLUMNY_PODGLADU: tuple[KolumnaWyniku[PodgladPisma], ...] = (
    KolumnaWyniku(nazwa="doreczono", naglowek="Doręczono"),
    KolumnaWyniku(nazwa="doreczenie_najpozniej", naglowek="Doręczenie najpóźniej"),
    KolumnaWyniku(nazwa="odpowiedz_do", naglowek="Odpowiedz do"),
    KolumnaWyniku(nazwa="skutki", naglowek="Skutki"),
)


def _pytanie_zapisu(p: PodgladPisma) -> str:
    return "Zapisać to pismo?"


def _zdanie_pisma(s: StanPisma) -> str:
    return " ".join(czesc for czesc in (f"Pismo {s.znak}.", s.uwaga) if czesc)


def _zdanie_wycofania(s: StanPisma | None) -> str:
    if s is None:
        return "Pismo wycofano."
    return f"Odpowiedź wycofano. {_zdanie_pisma(s)}"


def _zdanie_zgody(z: ZapisanaZgoda) -> str:
    return f"Zgoda na doręczenia na konto od {z.dzien.day}.{z.dzien.month:02d}.{z.dzien.year}."


def _zdanie_wycofania_zgody(z: ZapisanaZgoda) -> str:
    return f"Zgoda na doręczenia na konto wygasa z upływem {z.dzien.day}.{z.dzien.month:02d}.{z.dzien.year}."


type OperacjaPisma = (
    Operacja[PokazPisma, ListaPisma, StanPisma, Never]
    | Operacja[ZapiszPismo, StanPisma, Never, PodgladPisma]
    | Operacja[ZapiszOdpowiedz, StanPisma, Never, Never]
    | Operacja[DowodOdpowiedzi, StanPisma, Never, Never]
    | Operacja[OdbierzPismo, StanPisma, Never, Never]
    | Operacja[ZalatwPismo, StanPisma, Never, Never]
    | Operacja[WycofajPismo, StanPisma | None, Never, Never]
    | Operacja[ZapiszZgode, ZapisanaZgoda, Never, Never]
    | Operacja[WycofajZgode, ZapisanaZgoda, Never, Never]
)

OPERACJE_PISMA: tuple[OperacjaPisma, ...] = (
    Operacja(
        klucz="ordynacja.pisma",
        nazwa="Pisma od organów",
        opis="Pokazuje pisma od organów z dniem doręczenia, terminem odpowiedzi i uwagami.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPisma,
        wykonaj=usluga.lista_pism,
        pola=(),
        wynik=WynikLista(kolumny=_KOLUMNY_PISM, pusto="Nie ma pism od organów.", dodaj="ordynacja.pismo_zapisz"),
        menu=Menu(grupa="Rozrachunki", kolejnosc=80),
    ),
    Operacja(
        klucz="ordynacja.pismo_zapisz",
        nazwa="Zapisz pismo od organu",
        opis="Zapisuje pismo od organu i liczy dzień doręczenia oraz termin odpowiedzi.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPismo,
        wykonaj=usluga.zapisz_pismo,
        pola=(
            PoleWejscia(nazwa="nadawca", etykieta="Kto wysłał pismo", nazwy=_NAZWY_NADAWCY),
            PoleWejscia(nazwa="organ", etykieta="Organ", podpowiedzi=usluga.podpowiedzi_organow),
            PoleWejscia(nazwa="znak", etykieta="Znak pisma"),
            PoleWejscia(nazwa="sposob", etykieta="Sposób doręczenia", nazwy=_NAZWY_SPOSOBU),
            PoleWejscia(nazwa="data_zdarzenia", etykieta="Dzień wręczenia, awiza, odmowy albo wpływu"),
            PoleWejscia(
                nazwa="data_odebrania",
                etykieta="Dzień odbioru",
                podpowiedz="Zostaw puste, jeżeli pismo jeszcze nie odebrano.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="automatyczne", etykieta="Pismo wygenerowane automatycznie"),
            PoleWejscia(nazwa="obowiazek_konta", etykieta="Doręczanie na konto wynika z odrębnych przepisów"),
            PoleWejscia(
                nazwa="termin_jednostka", etykieta="Jednostka terminu odpowiedzi", nazwy=_NAZWY_JEDNOSTKI,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="termin_liczba", etykieta="Liczba dni albo miesięcy",
                podpowiedz="Z pisma, od 1 do 366 dni albo od 1 do 24 miesięcy.", nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pisma),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zapisz_pismo,
            pytanie=_pytanie_zapisu,
            dane=_KOLUMNY_PODGLADU,
            przycisk="Zapisz pismo",
        ),
        cofniecie="Wycofaj wpis z podaniem powodu.",
    ),
    Operacja(
        klucz="ordynacja.pismo_odpowiedz",
        nazwa="Zapisz odpowiedź na pismo",
        opis="Zapisuje odpowiedź na pismo od organu i sprawdza, czy zdążyła przed terminem.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOdpowiedz,
        wykonaj=usluga.zapisz_odpowiedz,
        pola=(
            PoleWejscia(nazwa="pismo_id", etykieta="Pismo"),
            PoleWejscia(nazwa="sposob", etykieta="Sposób wysłania odpowiedzi", nazwy=_NAZWY_ODPOWIEDZI),
            PoleWejscia(nazwa="znak", etykieta="Znak odpowiedzi"),
            PoleWejscia(nazwa="data_zdarzenia", etykieta="Dzień nadania, złożenia albo wysłania"),
            PoleWejscia(
                nazwa="dotarlo", etykieta="Dzień dotarcia do placówki albo urzędu",
                podpowiedz="Dla poczty spoza UE, urzędu i kuriera.", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dowod_otrzymania", etykieta="Dowód otrzymania wydany przez e-Doręczenia",
                podpowiedz="Tylko dla e-Doręczeń.", nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pisma),
        cofniecie="Wycofaj wpis z podaniem powodu.",
    ),
    Operacja(
        klucz="ordynacja.odpowiedz_dowod",
        nazwa="Dowód otrzymania odpowiedzi",
        opis="Wpisuje albo poprawia dzień dowodu otrzymania i dzień dotarcia odpowiedzi.",
        skutek=Skutek.ZAPIS,
        polecenie=DowodOdpowiedzi,
        wykonaj=usluga.dowod_odpowiedzi,
        pola=(
            PoleWejscia(nazwa="pismo_id", etykieta="Pismo"),
            PoleWejscia(
                nazwa="dowod_otrzymania", etykieta="Dzień dowodu otrzymania",
                podpowiedz="Tylko dla e-Doręczeń.", nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dotarlo", etykieta="Dzień dotarcia", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pisma),
    ),
    Operacja(
        klucz="ordynacja.pismo_odbierz",
        nazwa="Dzień odbioru pisma",
        opis="Zapisuje dzień odbioru pisma, który czekał na odbiór.",
        skutek=Skutek.ZAPIS,
        polecenie=OdbierzPismo,
        wykonaj=usluga.odbierz_pismo,
        pola=(
            PoleWejscia(nazwa="pismo_id", etykieta="Pismo"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień odbioru"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pisma),
    ),
    Operacja(
        klucz="ordynacja.pismo_zalatw",
        nazwa="Załatw pismo bez odpowiedzi",
        opis="Oznacza pismo jako załatwione bez odpowiedzi, z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZalatwPismo,
        wykonaj=usluga.zalatw_pismo,
        pola=(
            PoleWejscia(nazwa="pismo_id", etykieta="Pismo"),
            PoleWejscia(nazwa="powod", etykieta="Powód załatwienia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pisma),
    ),
    Operacja(
        klucz="ordynacja.pismo_wycofaj",
        nazwa="Wycofaj wpis pisma albo odpowiedzi",
        opis="Wycofuje pismo bez odpowiedzi albo samą odpowiedź, z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPismo,
        wykonaj=usluga.wycofaj_pismo,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Wpis"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
    ),
    Operacja(
        klucz="ordynacja.zgoda_e_us_zapisz",
        nazwa="Zgoda na doręczenia w e-US",
        opis="Zapisuje zgodę na doręczanie pism na konto w e-Urzędzie Skarbowym od wskazanego dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZgode,
        wykonaj=usluga.zapisz_zgode,
        pola=(PoleWejscia(nazwa="od", etykieta="Zgoda obowiązuje od"),),
        wynik=WynikKarta(zdanie=_zdanie_zgody),
    ),
    Operacja(
        klucz="ordynacja.zgoda_e_us_wycofaj",
        nazwa="Wycofanie zgody w e-US",
        opis="Wycofuje zgodę na doręczenia na konto w e-Urzędzie Skarbowym z dniem włącznie.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajZgode,
        wykonaj=usluga.wycofaj_zgode,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Ostatni dzień zgody"),),
        wynik=WynikKarta(zdanie=_zdanie_wycofania_zgody),
    ),
)
