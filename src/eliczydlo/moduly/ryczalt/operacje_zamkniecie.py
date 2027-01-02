"""Operacje zamknięcia ewidencji ryczałtu za miesiąc i rok: zamknięcie i otwarcie z potwierdzeniem. Bez reguł i SQL."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane_zamkniecie import (
    OtworzMiesiac,
    OtworzRok,
    PodgladZamkniecia,
    WynikZamkniecia,
    ZamknijMiesiac,
    ZamknijRok,
    okres_tekst,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta

_COFNIECIE_ZAMKNIECIA = "Okres otworzysz ponownie, podając powód."
_COFNIECIE_OTWARCIA = "Zamknij okres jeszcze raz."

_DANE_PODGLADU: tuple[KolumnaWyniku[PodgladZamkniecia], ...] = (
    KolumnaWyniku("liczba_wpisow", "Liczba wpisów"),
    KolumnaWyniku("suma", "Suma działalności"),
    KolumnaWyniku("suma_najmu", "Suma najmu prywatnego"),
    KolumnaWyniku("wedlug_stawek", "Według stawek"),
    KolumnaWyniku("bez_stawki", "Bez stawki"),
)


def _zdanie(wynik: WynikZamkniecia) -> str:
    return wynik.zdanie


def _pytanie_zamkniecia(p: PodgladZamkniecia) -> str:
    return " ".join((f"Zamknąć ewidencję ryczałtu za {okres_tekst(p.okres)}?", *p.skutki))


def _pytanie_otwarcia(p: PodgladZamkniecia) -> str:
    return " ".join((f"Otworzyć ewidencję ryczałtu za {okres_tekst(p.okres)}?", *p.skutki))


type OperacjaZamkniecia = (
    Operacja[ZamknijMiesiac, WynikZamkniecia, Never, PodgladZamkniecia]
    | Operacja[OtworzMiesiac, WynikZamkniecia, Never, PodgladZamkniecia]
    | Operacja[ZamknijRok, WynikZamkniecia, Never, PodgladZamkniecia]
    | Operacja[OtworzRok, WynikZamkniecia, Never, PodgladZamkniecia]
)

OPERACJE_ZAMKNIECIA: tuple[OperacjaZamkniecia, ...] = (
    Operacja(
        klucz="ryczalt.zamknij_miesiac",
        nazwa="Zamknij miesiąc ewidencji",
        opis="Zamyka ewidencję ryczałtu za miesiąc. Wpisów z zamkniętego miesiąca nie dopiszesz ani nie poprawisz.",
        skutek=Skutek.ZAPIS,
        polecenie=ZamknijMiesiac,
        wykonaj=usluga.zamknij_miesiac,
        pola=(PoleWejscia("miesiac", "Miesiąc", podpowiedz="Miesiąc RRRR-MM."),),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZAMKNIECIA,
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zamknij_miesiac,
            pytanie=_pytanie_zamkniecia,
            dane=_DANE_PODGLADU,
            przycisk="Zamknij miesiąc",
        ),
        dzien=lambda p: p.miesiac.do,
        dostepnosc=usluga.dostepnosc_ewidencji,
    ),
    Operacja(
        klucz="ryczalt.otworz_miesiac",
        nazwa="Otwórz miesiąc ewidencji",
        opis="Otwiera zamknięty miesiąc ewidencji ryczałtu, żeby można było dopisać albo poprawić wpisy.",
        skutek=Skutek.ZAPIS,
        polecenie=OtworzMiesiac,
        wykonaj=usluga.otworz_miesiac,
        pola=(
            PoleWejscia("miesiac", "Miesiąc", podpowiedz="Miesiąc RRRR-MM."),
            PoleWejscia("powod", "Powód otwarcia", podpowiedz="Dlaczego okres wraca do poprawek."),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_OTWARCIA,
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_otworz_miesiac,
            pytanie=_pytanie_otwarcia,
            dane=_DANE_PODGLADU,
            przycisk="Otwórz miesiąc",
        ),
        dzien=lambda p: p.miesiac.do,
        dostepnosc=usluga.dostepnosc_ewidencji,
    ),
    Operacja(
        klucz="ryczalt.zamknij_rok",
        nazwa="Zamknij rok ewidencji",
        opis="Zamyka ewidencję ryczałtu za rok. Wszystkie miesiące z ewidencją muszą być wcześniej zamknięte.",
        skutek=Skutek.ZAPIS,
        polecenie=ZamknijRok,
        wykonaj=usluga.zamknij_rok,
        pola=(PoleWejscia("rok", "Rok", podpowiedz="Rok RRRR."),),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZAMKNIECIA,
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zamknij_rok,
            pytanie=_pytanie_zamkniecia,
            dane=_DANE_PODGLADU,
            przycisk="Zamknij rok",
            przepisz=lambda p: str(p.okres.od.year),
        ),
        dzien=lambda p: date(p.rok, 12, 31),
        dostepnosc=usluga.dostepnosc_ewidencji,
    ),
    Operacja(
        klucz="ryczalt.otworz_rok",
        nazwa="Otwórz rok ewidencji",
        opis="Otwiera zamknięty rok ewidencji ryczałtu. Miesiące tego roku zostają zamknięte, dopóki ich nie otworzysz.",
        skutek=Skutek.ZAPIS,
        polecenie=OtworzRok,
        wykonaj=usluga.otworz_rok,
        pola=(
            PoleWejscia("rok", "Rok", podpowiedz="Rok RRRR."),
            PoleWejscia("powod", "Powód otwarcia", podpowiedz="Dlaczego rok wraca do poprawek."),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_OTWARCIA,
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_otworz_rok,
            pytanie=_pytanie_otwarcia,
            dane=_DANE_PODGLADU,
            przycisk="Otwórz rok",
        ),
        dzien=lambda p: date(p.rok, 12, 31),
        dostepnosc=usluga.dostepnosc_ewidencji,
    ),
)
