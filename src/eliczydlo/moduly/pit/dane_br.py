"""Dane ulgi B+R: koszty kwalifikowane i ich rodzaje, wejście reguły `pit.br_koszty`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajKosztuBr(Enum):
    PRACA = auto()
    ZLECENIE = auto()
    MATERIALY = auto()
    SPRZET = auto()
    EKSPERTYZY = auto()
    APARATURA = auto()
    USLUGA_APARATURY = auto()
    PATENT = auto()
    PRACE_ROZWOJOWE = auto()
    AMORTYZACJA = auto()
    BUDYNKI_CBR = auto()
    USLUGI_CBR = auto()


@dataclass(frozen=True, slots=True)
class KosztBr:
    id: int
    rodzaj: RodzajKosztuBr
    # Koszt podatkowy przed podziałem, całej firmy.
    kwota: Decimal
    # Czas B+R w minutach, m² albo grosze części; 1, gdy całość.
    czesc_br: int
    # Ta sama miara dla całości; 1, gdy całość.
    calosc: int
    # Część już kwalifikowana, którą zwrócono w dowolnej formie.
    zwrocono: Decimal
    # Koszt wszedł do dochodu zwolnionego decyzją o wsparciu albo ze strefy.
    w_zwolnieniu: bool
    # Koszt odliczono już od podstawy.
    odliczony_inaczej: bool
    badania_podstawowe: bool
    # Umowa z podmiotem z art. 26e ust. 4.
    umowa_z_uczelnia: bool
    # Koszt poniesiony, gdy firma miała status centrum.
    w_statusie_cbr: bool
    # Udział z dnia kosztu; 1 i 1 u właściciela JDG.
    udzial_licznik: int
    udzial_mianownik: int


@dataclass(frozen=True, slots=True)
class KosztyBr:
    koszty: tuple[KosztBr, ...]
    # Odpowiedź roczna: None znaczy brak odpowiedzi.
    msp: bool | None
    # Art. 26e ust. 3h pkt 1 albo 2 w odpowiedzi rocznej.
    pomoc_wykluczona: bool
    # Przychód podatnika z całego źródła.
    przychod_dzialalnosci: Decimal
    # Koszty z ust. 3a przyjęte wcześniej w tym roku; 0 na początku.
    limit_cbr_zuzyty: Decimal


@dataclass(frozen=True, slots=True)
class ResztaRoku:
    # Wiersz ulga_kwota, z którego pochodzi reszta.
    id: int
    # Rok, w którym reszta powstała.
    rok: int
    # Część ulgi jeszcze nieodliczona; zawsze większa od zera.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class UlgaBr:
    # Cały dochód ze źródła; ujemny znaczy stratę.
    dochod_dzialalnosci: Decimal
    # Dochód po stracie, składkach i wcześniejszych ulgach. Od niego liczy się limit.
    dochod_dostepny: Decimal
    # Wynik `pit.br_koszty`, czyli ulga przysługująca za ten rok przed limitem dochodu.
    przyslugujace: Decimal
    # Od najstarszej. Przepis nie ustala kolejności, a starsza wygasa wcześniej.
    reszty: tuple[ResztaRoku, ...]


@dataclass(frozen=True, slots=True)
class ZwrotBr:
    # Ulga nieodliczona w roku rozpoczęcia, od której liczy się zwrot.
    nieodliczone: Decimal
    rok_rozpoczecia: int
    # Odpowiedź o małej albo średniej firmie; None znaczy brak odpowiedzi.
    msp: bool | None
    wczesniejsza_dzialalnosc: bool


@dataclass(frozen=True, slots=True)
class OddanieZwrotu:
    # Zwrot wykazany w zeznaniu, który może trzeba oddać.
    kwota: Decimal
    # Rok zeznania, w którym wykazano zwrot.
    rok_zeznania: int
    dzien_zdarzenia: date
