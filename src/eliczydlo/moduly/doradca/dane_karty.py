"""Typy karty doradcy: pola pliku karty, rodzaje liczeń i wyniki liczeń pokazywane na karcie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.odmowa import OpisOdmowy, Podstawa
from eliczydlo.silnik.slad import Kwota
from eliczydlo.silnik.wybor import Gdy


class StronaOrzeczenia(Enum):
    ZA = auto()
    PRZECIW = auto()
    NEUTRALNE = auto()


class Pewnosc(Enum):
    PRZEPIS_WPROST = auto()
    UTRWALONA_LINIA = auto()
    SPORNE = auto()
    BRAK_ZAKAZU = auto()
    RYZYKOWNE = auto()


class Ocenia(Enum):
    PROGRAM = auto()
    CZLOWIEK = auto()
    URZAD = auto()


class TypPytania(Enum):
    WYBOR = auto()
    DATA = auto()
    KWOTA = auto()


class RodzajKarty(Enum):
    PO_TERMINIE = auto()
    TERMIN = auto()
    OKAZJA = auto()
    CEL = auto()


class StanKarty(Enum):
    SZKIC = auto()
    DO_POKAZANIA = auto()


class RodzajLiczenia(Enum):
    KWOTA_SPRAWY = auto()
    ODSETKI = auto()
    SUMA = auto()
    LICZNIK_JPK = auto()
    TERMIN = auto()
    WZOR = auto()


# Żaden z pierwszych rodzajów liczenia nie daje tabeli, więc lista jest pusta.
RODZAJE_TABEL: tuple[RodzajLiczenia, ...] = ()


@dataclass(frozen=True, slots=True)
class PodstawaKarty:
    podstawa: Podstawa
    # Puste skróty oznaczają, że brzmienia nie da się porównać, więc ważność karty jest krótsza.
    sha256: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Ostrzezenie:
    tekst: str
    podstawy: tuple[PodstawaKarty, ...]
    bez_przepisu: str


@dataclass(frozen=True, slots=True)
class OdpowiedzPytania:
    kod: str
    tekst: str
    # Zdanie pokazane po wybraniu tej odpowiedzi.
    wskazowka: str = ""


@dataclass(frozen=True, slots=True)
class Warunek:
    tekst: str
    fakt: str
    rowne: tuple[str, ...]
    ocenia: Ocenia


@dataclass(frozen=True, slots=True)
class Pytanie:
    fakt: str
    tresc: str
    typ: TypPytania
    odpowiedzi: tuple[OdpowiedzPytania, ...]
    po_co: str
    # Pary fakt i wartość. Pytanie pokazuje się, gdy zgadzają się wszystkie.
    gdy: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class DanaKroku:
    pole: str
    wartosc: str


@dataclass(frozen=True, slots=True)
class Krok:
    tekst: str
    # Pusta operacja oznacza krok, który jest tylko zdaniem.
    operacja: str
    dane: tuple[DanaKroku, ...]


@dataclass(frozen=True, slots=True)
class Rozstrzygniecie:
    sygnatura: str
    data: str
    strona: StronaOrzeczenia
    teza: str
    adres: str
    rodzaj: str


@dataclass(frozen=True, slots=True)
class Liczenie:
    nazwa: str
    etykieta: str
    rodzaj: RodzajLiczenia
    parametry: tuple[tuple[str, str], ...]
    wzor: str
    dane: str


@dataclass(frozen=True, slots=True)
class Najpierw:
    tekst: str
    do_kiedy: str
    ile: str
    tekst_bez_kwoty: str
    ile_bez_kwoty: str
    podstawy: tuple[PodstawaKarty, ...]


@dataclass(frozen=True, slots=True)
class Dowod:
    kod: str
    tekst: str


@dataclass(frozen=True, slots=True)
class Wyjscie:
    kod: str
    nazwa: str
    dotyczy: tuple[Gdy, ...]
    warunki: tuple[Warunek, ...]
    kroki: tuple[Krok, ...]
    do_kiedy: str
    co_zamyka: str
    koszt: str
    ryzyko: str
    pewnosc: Pewnosc
    zalezy_od: str
    ochrona: str
    skutek_w_ksiegach: str
    operacja_w_programie: str
    dowody: tuple[Dowod, ...]
    podstawy: tuple[PodstawaKarty, ...]
    rozstrzygniecia: tuple[Rozstrzygniecie, ...]
    wstrzymane: str
    obowiazuje_od: date | None
    obowiazuje_do: date | None


@dataclass(frozen=True, slots=True)
class Karta:
    kod: str
    tytul: str
    skrot_listy: str
    sytuacja: str
    okno_czasu: str
    dotyczy: tuple[Gdy, ...]
    # Zdanie dla użytkownika innej formy, na przykład „czynnych podatników VAT”.
    kogo: str
    rodzaj: RodzajKarty
    stan: StanKarty
    sprawdzono: date
    wazna_do: date
    przykrywa: tuple[str, ...]
    slowa: tuple[str, ...]
    najpierw: Najpierw
    pytania: tuple[Pytanie, ...]
    do_ustalenia: tuple[str, ...]
    liczenia: tuple[Liczenie, ...]
    wyjscia: tuple[Wyjscie, ...]
    poza_skala: tuple[Ostrzezenie, ...]
    mity: tuple[Ostrzezenie, ...]
    kiedy_do_doradcy: str


@dataclass(frozen=True, slots=True)
class Odpowiedz:
    fakt: str
    # Kod odpowiedzi, data RRRR-MM-DD, kwota 8000.00 albo nie_wiem.
    wartosc: str


@dataclass(frozen=True, slots=True)
class WierszWariantu:
    nazwa: str
    na_reke: Kwota | None
    warunek: str
    powod: OpisOdmowy | None


@dataclass(frozen=True, slots=True)
class WynikLiczenia:
    nazwa: str
    etykieta: str
    kwota: Kwota | None
    dzien: date | None
    liczba: int | None
    powod: OpisOdmowy | None
    dopisek: str
    wiersze: tuple[WierszWariantu, ...] = ()
    zalozenia: str = ""
