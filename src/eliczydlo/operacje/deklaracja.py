"""Deklaracja operacji: jeden opis daje polecenie CLI, trasę, formularz, wynik, odmowę i dostęp zdalny."""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from pathlib import PurePath
from typing import TYPE_CHECKING, Never

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.wybor import Gdy

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu
    from eliczydlo.silnik.odmowa import OpisOdmowy
    from eliczydlo.silnik.wybor import Dostepnosc
    from eliczydlo.strona.widok import RodzajKolumny, RodzajPola, Ton


class Skutek(Enum):
    # SIEC: funkcja używa k.porty, także do pobrania
    ODCZYT = auto()
    ZAPIS = auto()
    SIEC = auto()


class Zakres(Enum):
    # PROGRAM działa bez otwartej bazy firmy
    FIRMA = auto()
    PROGRAM = auto()


class StanWykonania(Enum):
    ZLECONE = auto()
    W_TOKU = auto()
    WYKONANE = auto()
    ODMOWA = auto()
    NIEPEWNE = auto()
    BLAD = auto()


type Nazwy = tuple[tuple[Enum, str], ...]

# Funkcja zakresu FIRMA dostaje `Kontekst`, a zakresu PROGRAM `KontekstProgramu`. Jeden typ parametru
# nie obejmuje obu bez zwężenia, więc deklaracja przyjmuje jeden z tych dwóch wariantów.
type WykonajFunkcja[D, W] = Callable[[Kontekst, D], W] | Callable[[KontekstProgramu, D], W]
type PodgladFunkcja[D, P] = Callable[[Kontekst, D], P] | Callable[[KontekstProgramu, D], P]

# Kody kontroli pliku z wejścia. Reguła jest jedna dla CLI, zdalnego wejścia i strony.
KOD_ZLE_ROZSZERZENIE = "operacje.zle_rozszerzenie"
KOD_PLIK_ZA_DUZY = "operacje.plik_za_duzy"


@dataclass(frozen=True, slots=True)
class PoleWejscia:
    nazwa: str
    etykieta: str
    podpowiedz: str = ""
    rodzaj: RodzajPola | None = None
    nazwy: Nazwy = ()
    wybory: Callable[[Kontekst, date], tuple[tuple[str, str], ...]] | None = None
    # Wartość widoczna w formularzu, nie w CLI
    podstaw: Callable[[Kontekst], str] | None = None
    pozycje: tuple[PoleWejscia, ...] = ()
    gdy: Gdy = Gdy()
    nieobowiazkowe: bool = False
    sekcja: str = ""
    ukryte: bool = False
    poufne: bool = False
    limit_bajtow: int | None = None
    rozszerzenia: tuple[str, ...] = ()
    # Tylko pole tekstowe, a wpisać wolno inną wartość
    podpowiedzi: Callable[[Kontekst], tuple[str, ...]] | None = None


@dataclass(frozen=True, slots=True)
class KolumnaWyniku[R]:
    nazwa: str
    naglowek: str
    rodzaj: RodzajKolumny | None = None
    nazwy: Nazwy = ()
    gdy: Gdy = Gdy()
    brak: str = "brak"
    drugorzedna: bool = False
    ton: Callable[[R], Ton] | None = None
    adres: Callable[[R], str] | None = None


@dataclass(frozen=True, slots=True)
class CzynnoscWiersza[R]:
    # (pole polecenia, pole wiersza)
    operacja: str
    z_wiersza: tuple[tuple[str, str], ...]
    # Pusty tekst znaczy, że czynność jest dostępna
    blokada: Callable[[R], str]


@dataclass(frozen=True, slots=True)
class FiltrListy[R]:
    klucz: str
    etykieta: str
    warunek: Callable[[R], bool]


@dataclass(frozen=True, slots=True)
class WynikLista[R]:
    kolumny: tuple[KolumnaWyniku[R], ...]
    pusto: str
    # Klucz operacji dodania
    dodaj: str = ""
    panel: tuple[KolumnaWyniku[R], ...] = ()
    czynnosci: tuple[CzynnoscWiersza[R], ...] = ()
    filtry: tuple[FiltrListy[R], ...] = ()
    szukaj: tuple[str, ...] = ()
    # (kolumna, pole wyniku z gotową sumą)
    suma: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class WynikKarta[W]:
    zdanie: Callable[[W], str]
    pola: tuple[KolumnaWyniku[W], ...] = ()


@dataclass(frozen=True, slots=True)
class WynikPlik:
    # Wynik jest plikiem, tylko przy ODCZYT
    limit_bajtow: int


@dataclass(frozen=True, slots=True)
class WieleDokumentow[P]:
    pytanie: Callable[[int], str]
    przycisk: Callable[[int], str]
    # Etykieta i wartość jednego dokumentu
    wiersz: Callable[[P], tuple[str, str]]
    # Zdania o całej liście
    podsumowanie: Callable[[Kontekst, tuple[int, ...]], tuple[str, ...]] | None = None


@dataclass(frozen=True, slots=True)
class KrokPotwierdzenia[D, P]:
    podglad: PodgladFunkcja[D, P]
    pytanie: Callable[[P], str]
    dane: tuple[KolumnaWyniku[P], ...]
    przycisk: str
    przepisz: Callable[[P], str] | None = None
    wiele: WieleDokumentow[P] | None = None


@dataclass(frozen=True, slots=True)
class Menu:
    grupa: str
    kolejnosc: int
    # False chowa tylko pozycję menu
    widoczne: Callable[[Kontekst], bool] | None = None


@dataclass(frozen=True, slots=True)
class CofaOperacja:
    # Klucz operacji cofającej, jej pole z identyfikatorem i pole wyniku z tym identyfikatorem
    operacja: str
    pole_polecenia: str
    pole_wyniku: str
    # Dalsze pary (pole polecenia, pole wyniku)
    dodatkowe: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Operacja[D, W, R, P]:
    klucz: str
    nazwa: str
    opis: str
    skutek: Skutek
    polecenie: type[D]
    wykonaj: WykonajFunkcja[D, W]
    pola: tuple[PoleWejscia, ...]
    wynik: WynikLista[R] | WynikKarta[W] | WynikPlik
    cofniecie: str = ""
    potwierdzenie: KrokPotwierdzenia[D, P] | None = None
    zakres: Zakres = Zakres.FIRMA
    # Tylko PROGRAM: wykonuje CLI, strona daje sam podgląd
    osobny_proces: bool = False
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None = None
    dzien: Callable[[D], date] | None = None
    stan_wyniku: Callable[[W], StanWykonania | OpisOdmowy] | None = None
    # str to id_polecenia wysyłki
    odczytaj_wynik: Callable[[Kontekst, str], W | None] | None = None
    po_niepewnym: tuple[str, ...] = ()
    menu: Menu | None = None
    ekran: str = ""
    tylko_lokalnie: bool = False
    cofa_operacja: CofaOperacja | None = None
    # Tylko PROGRAM: czyta zapisany wynik wcześniejszego przebiegu, zanim program policzy podgląd albo wykona funkcję.
    # Zwraca wynik, gdy id już był użyty z tymi samymi danymi, `OpisOdmowy` przy innych danych, a None przy nowym id.
    zapisany_wynik: Callable[[KontekstProgramu, D], W | OpisOdmowy | None] | None = None

    def __post_init__(self) -> None:
        typy = typy_pol(self.polecenie)
        if self.zapisany_wynik is not None and self.zakres is not Zakres.PROGRAM:
            raise ValueError(f"Operacja {self.klucz}: zapisany_wynik wymaga zakresu PROGRAM")
        if self.osobny_proces and self.zakres is not Zakres.PROGRAM:
            raise ValueError(f"Operacja {self.klucz}: osobny_proces wymaga zakresu PROGRAM")
        if isinstance(self.wynik, WynikPlik) and self.skutek is not Skutek.ODCZYT:
            raise ValueError(f"Operacja {self.klucz}: wynik będący plikiem wymaga skutku ODCZYT")
        rozwiniete = list(_pola_z_typami(self.klucz, self.pola, typy))
        # Pole ukryte typu, którego formularz nie przenosi, nie ma wejścia, więc usługa musi dostać wartość domyślną.
        domyslne = {
            pole.name
            for pole in dataclasses.fields(self.polecenie)
            if pole.default is not dataclasses.MISSING or pole.default_factory is not dataclasses.MISSING
        }
        for nazwa in ukryte_zlozone(self.polecenie, self.pola):
            if nazwa not in domyslne:
                raise ValueError(
                    f"Operacja {self.klucz}: pole ukryte {nazwa} ma typ, którego formularz nie przenosi, "
                    "i nie ma wartości domyślnej w poleceniu."
                )
        wiele = self.potwierdzenie is not None and self.potwierdzenie.wiele is not None

        for pole, adnotacja in rozwiniete:
            typ, opcjonalne = _bez_none(adnotacja)
            if isinstance(typ, type) and issubclass(typ, Enum):
                nazwane = {wartosc for wartosc, _ in pole.nazwy}
                if any(wartosc not in nazwane for wartosc in typ):
                    raise ValueError(f"Operacja {self.klucz}: pole {pole.nazwa} ma Enum bez nazwy dla wartości")
            if typ is Plik:
                if pole.limit_bajtow is None:
                    raise ValueError(f"Operacja {self.klucz}: pole pliku {pole.nazwa} nie ma limit_bajtow")
                # Rozszerzenie to ostatni człon nazwy (`suffix`), więc wpis z dwiema kropkami nigdy by nie pasował
                if any(
                    not rozszerzenie.startswith(".")
                    or rozszerzenie.count(".") != 1
                    or rozszerzenie != rozszerzenie.lower()
                    for rozszerzenie in pole.rozszerzenia
                ):
                    raise ValueError(
                        f"Operacja {self.klucz}: rozszerzenia pola {pole.nazwa} mają być z kropką "
                        "i małymi literami, np. '.csv'"
                    )
            elif pole.limit_bajtow is not None or pole.rozszerzenia:
                raise ValueError(f"Operacja {self.klucz}: limit_bajtow i rozszerzenia są tylko przy polu pliku")
            if typ is Plik and self.skutek is Skutek.SIEC:
                raise ValueError(f"Operacja {self.klucz}: Plik razem z SIEC, najpierw zapisz plik osobną operacją")
            if pole.poufne:
                if self.skutek is Skutek.ODCZYT:
                    raise ValueError(f"Operacja {self.klucz}: pole poufne razem z ODCZYT")
                if self.skutek is Skutek.SIEC and (not self.tylko_lokalnie or wiele):
                    raise ValueError(f"Operacja {self.klucz}: pole poufne przy SIEC wymaga tylko_lokalnie i bez wiele")
                if self.potwierdzenie is not None and not opcjonalne:
                    raise ValueError(f"Operacja {self.klucz}: pole poufne przy potwierdzeniu ma typ X | None")
            if pole.podpowiedzi is not None and (typ is not str or pole.wybory is not None):
                raise ValueError(f"Operacja {self.klucz}: podpowiedzi tylko w polu str i bez wybory")

        if self.skutek is Skutek.SIEC and self.potwierdzenie is not None:
            if self.stan_wyniku is None:
                raise ValueError(f"Operacja {self.klucz}: wysyłka z potwierdzeniem bez stan_wyniku")
            if self.odczytaj_wynik is None:
                raise ValueError(f"Operacja {self.klucz}: wysyłka z potwierdzeniem bez odczytaj_wynik")
        if wiele and (self.skutek is not Skutek.SIEC or len(self.pola) != 1 or typy.get(self.pola[0].nazwa) is not int):
            raise ValueError(f"Operacja {self.klucz}: wiele wymaga SIEC z jednym polem int")

        kolumny: list[KolumnaWyniku[Never]] = []
        if isinstance(self.wynik, WynikLista):
            if len(self.wynik.kolumny) > 6:
                raise ValueError(f"Operacja {self.klucz}: najwyżej 6 kolumn w tabeli, resztę daj do panel")
            kolumny.extend(self.wynik.kolumny)
            kolumny.extend(self.wynik.panel)
        elif isinstance(self.wynik, WynikKarta):
            kolumny.extend(self.wynik.pola)
        if self.potwierdzenie is not None:
            kolumny.extend(self.potwierdzenie.dane)
        zalezy_od_dnia = (
            self.dostepnosc is not None
            or any(pole.gdy != Gdy() for pole, _ in rozwiniete)
            or any(kolumna.gdy != Gdy() for kolumna in kolumny)
        )
        if zalezy_od_dnia and self.dzien is None:
            raise ValueError(f"Operacja {self.klucz}: gdy albo dostepnosc wymaga dzien")

        if self.menu is not None and self.ekran:
            raise ValueError(f"Operacja {self.klucz}: menu razem z ekran")


def typy_pol(klasa: type) -> dict[str, object]:
    """Pola dataklasy z adnotacjami, bo po typach wybiera się Plik, liczbę i pola pozycji."""
    if not dataclasses.is_dataclass(klasa):
        raise TypeError(f"{klasa.__name__} nie jest dataklasą")
    adnotacje: dict[str, object] = typing.get_type_hints(klasa)
    return {pole.name: adnotacje[pole.name] for pole in dataclasses.fields(klasa)}


def sprawdz_plik(pole: PoleWejscia, nazwa_pliku: str, rozmiar: int) -> None:
    """Rozszerzenie z deklaracji i limit bajtów pola pliku.

    Odmowa wskazuje pole, a wołający dokłada jego pełną nazwę przez `z_polem`.
    """
    if pole.rozszerzenia:
        rozszerzenie = PurePath(nazwa_pliku).suffix.lower()
        if rozszerzenie not in pole.rozszerzenia:
            raise Odmowa(
                kod=KOD_ZLE_ROZSZERZENIE,
                komunikat=f"Plik „{nazwa_pliku}” nie ma dozwolonego rozszerzenia.",
                co_dalej=f"Wybierz plik o rozszerzeniu: {', '.join(pole.rozszerzenia)}.",
                pole=pole.nazwa,
            )
    if pole.limit_bajtow is not None and rozmiar > pole.limit_bajtow:
        raise Odmowa(
            kod=KOD_PLIK_ZA_DUZY,
            komunikat=f"Plik „{nazwa_pliku}” ma {rozmiar} bajtów, a limit tego pola to {pole.limit_bajtow}.",
            co_dalej="Wybierz mniejszy plik.",
            pole=pole.nazwa,
        )


def _bez_none(adnotacja: object) -> tuple[object, bool]:
    # `X | None` to pole nieobowiązkowe w poleceniu i jedyna dopuszczalna postać pola poufnego przy potwierdzeniu
    argumenty = typing.get_args(adnotacja)
    if typing.get_origin(adnotacja) in (typing.Union, types.UnionType) and type(None) in argumenty:
        reszta = tuple(argument for argument in argumenty if argument is not type(None))
        if len(reszta) == 1:
            return reszta[0], True
    return adnotacja, False


# Typy, które formularz przenosi jako `<input type="hidden">`. Reszta to typy złożone, np. dataklasa kursu.
_PRZENOSI_SIE = (int, str, date, bool)


def _przenosi_sie(typ: object) -> bool:
    return typ in _PRZENOSI_SIE or (isinstance(typ, type) and issubclass(typ, Enum))


def ukryte_zlozone(polecenie: type, pola: tuple[PoleWejscia, ...]) -> frozenset[str]:
    """Nazwy pól ukrytych, których typu formularz nie przenosi. Ich wartość bierze usługa z domyślnej wartości."""
    typy = typy_pol(polecenie)
    return frozenset(
        pole.nazwa for pole in pola if pole.ukryte and not _przenosi_sie(_bez_none(typy[pole.nazwa])[0])
    )


def zagniezdzona_jednostkowa(pole: PoleWejscia, adnotacja: object) -> bool:
    """Pole z `pozycje` i typem pojedynczej dataklasy (np. `prawo: DanePrawa | None`) to jedna zagnieżdżona dataklasa.

    Jej pola mają w wejściu prefiks z kropką, np. `prawo.sposob`. Krotka `tuple[X, ...]` to inna droga i tu się nie liczy.
    """
    typ, _ = _bez_none(adnotacja)
    return bool(pole.pozycje) and typing.get_origin(typ) is None and isinstance(typ, type) and dataclasses.is_dataclass(typ)


def _pola_z_typami(
    klucz: str, pola: tuple[PoleWejscia, ...], typy: dict[str, object]
) -> Iterator[tuple[PoleWejscia, object]]:
    # Każde pole dataklasy musi mieć PoleWejscia, a pozycje `tuple[X, ...]` i zagnieżdżona dataklasa opisują swoje pola
    nazwy = {pole.nazwa for pole in pola}
    for nazwa in typy:
        if nazwa not in nazwy:
            raise ValueError(f"Operacja {klucz}: pole {nazwa} nie ma PoleWejscia")
    for pole in pola:
        if pole.nazwa not in typy:
            raise ValueError(f"Operacja {klucz}: PoleWejscia {pole.nazwa} nie ma pola w dataklasie polecenia")
        adnotacja = typy[pole.nazwa]
        yield pole, adnotacja
        typ, _ = _bez_none(adnotacja)
        if typing.get_origin(typ) is tuple:
            (element, *_) = typing.get_args(typ)
            if isinstance(element, type) and dataclasses.is_dataclass(element):
                yield from _pola_z_typami(klucz, pole.pozycje, typy_pol(element))
        elif zagniezdzona_jednostkowa(pole, adnotacja):
            yield from _pola_z_typami(klucz, pole.pozycje, typy_pol(typ))
