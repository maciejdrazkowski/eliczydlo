"""Zgłoszenia ulg firmy: rodzaje, podatnik, reszty z lat wcześniejszych i treść każdego zgłoszenia.

Typy wszystkich zgłoszeń powstają już tutaj, żeby dopasowania po rodzaju były pełne od początku.
Dane reguł poszczególnych ulg dopisują kolejne części modułu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import assert_never

from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.silnik.firma import Cechy


class RodzajUlgi(Enum):
    PROTOTYP = "prototyp"
    ZWIEKSZENIE_PRZYCHODOW = "zwiekszenie_przychodow"
    TERMOMODERNIZACJA = "termomodernizacja"
    SPORT_KULTURA_NAUKA = "sport_kultura_nauka"
    ZABYTKI = "zabytki"
    ASI = "asi"
    TERMINAL = "terminal"
    WOT = "wot"
    ROBOTYZACJA = "robotyzacja"


class RodzajZgloszenia(Enum):
    ULGA = "ulga"
    DOLICZENIE = "doliczenie"


class WczesniejszeUlgi(Enum):
    # Odpowiedź wymagana, bez wartości domyślnej.
    NIE_BYLO = "nie_bylo"
    WPISANE = "wpisane"


def ulga_kwoty(rodzaj: RodzajUlgi) -> Ulga | None:
    """Odpowiednik ulgi w tabeli `ulga_kwota`. Sponsoring nie ma reszty ani doliczenia, więc nie trafia tam."""
    match rodzaj:
        case RodzajUlgi.PROTOTYP:
            return Ulga.PROTOTYP
        case RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW:
            return Ulga.ZWIEKSZENIE_PRZYCHODOW
        case RodzajUlgi.TERMOMODERNIZACJA:
            return Ulga.TERMOMODERNIZACJA
        case RodzajUlgi.SPORT_KULTURA_NAUKA:
            return None
        case RodzajUlgi.ZABYTKI:
            return Ulga.ZABYTKI
        case RodzajUlgi.ASI:
            return Ulga.ASI
        case RodzajUlgi.TERMINAL:
            return Ulga.TERMINAL
        case RodzajUlgi.WOT:
            return Ulga.WOT
        case RodzajUlgi.ROBOTYZACJA:
            return Ulga.ROBOTYZACJA
        case _:
            assert_never(rodzaj)


@dataclass(frozen=True, slots=True)
class ResztaUlgiZLat:
    # 31.12 roku, od którego biegną lata odliczenia, i kwota jeszcze nieodliczona.
    koniec_roku_liczenia: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PodatnikUlgi:
    # Trwały klucz osoby (None to właściciel JDG), cechy na dzień i udziały roku w kolejności okien.
    osoba_id: int | None
    cechy: Cechy
    udzialy: tuple[tuple[int, int], ...]


# Zgłoszenie dla prototypu: ust. 5, 6, 9 pkt 2, ust. 10 i ust. 3 i 4 ustawy o PIT.
@dataclass(frozen=True, slots=True)
class ZgloszeniePrototyp:
    rok: int
    wspolnik_id: str | None
    koszty_produkcji: Decimal
    koszty_wprowadzenia: Decimal
    zwrocone_lub_odliczone: Decimal
    w_dochodzie_zwolnionym: Decimal
    produkt_z_prac_br: bool
    udzial_licznik: int | None
    udzial_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DanePrototyp:
    koszty_produkcji: Decimal
    koszty_wprowadzenia: Decimal
    zwrocone_lub_odliczone: Decimal
    w_dochodzie_zwolnionym: Decimal
    produkt_z_prac_br: bool
    udzial_licznik: int
    udzial_mianownik: int
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


@dataclass(frozen=True, slots=True)
class WydatekTermo:
    koniec_roku_pierwszego_wydatku: date
    wydatki: Decimal
    vat_odliczony: Decimal
    dofinansowanie_i_zwroty: Decimal
    ujete_gdzie_indziej: Decimal


@dataclass(frozen=True, slots=True)
class ZgloszenieTermo:
    rok: int
    wspolnik_id: str | None
    wczesniejsze: WczesniejszeUlgi
    pozycje: tuple[WydatekTermo, ...]


@dataclass(frozen=True, slots=True)
class DaneTermo:
    pozycje: tuple[WydatekTermo, ...]
    zgloszono_wczesniej: Decimal
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


class RodzajZabytku(Enum):
    FUNDUSZ_REMONTOWY = "fundusz_remontowy"
    PRACE = "prace"


@dataclass(frozen=True, slots=True)
class WydatekZabytek:
    rodzaj: RodzajZabytku
    wydatki: Decimal
    vat_odliczony: Decimal
    wylaczone: Decimal
    wlasciciel_w_dniu_wydatku: bool
    pozwolenie: bool | None
    dzien_zaswiadczenia: date | None


@dataclass(frozen=True, slots=True)
class ZgloszenieZabytki:
    rok: int
    wspolnik_id: str | None
    dzien_zlozenia_zeznania: date
    pozycje: tuple[WydatekZabytek, ...]


@dataclass(frozen=True, slots=True)
class DaneZabytki:
    dzien_zlozenia_zeznania: date
    pozycje: tuple[WydatekZabytek, ...]
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


@dataclass(frozen=True, slots=True)
class PozycjaDoliczeniaTermo:
    koniec_roku_pierwszego_wydatku: date
    zwrot_w_roku: Decimal
    prace_trwaja: bool
    dzien_zakonczenia: date | None
    doliczono_poza_programem: Decimal


@dataclass(frozen=True, slots=True)
class ZgloszenieDoliczeniaTermo:
    rok: int
    wspolnik_id: str | None
    wczesniejsze: WczesniejszeUlgi
    pozycje: tuple[PozycjaDoliczeniaTermo, ...]


@dataclass(frozen=True, slots=True)
class OdliczonoWRoku:
    # Czynne odliczenie termomodernizacji z roku `rok`, którego część trzeba doliczyć.
    rok: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class KwotyDoliczeniaTermo:
    koniec_roku_pierwszego_wydatku: date
    zwrot_w_roku: Decimal
    dzien_zakonczenia: date | None
    odliczono: Decimal
    doliczono_wczesniej: Decimal
    # Suma `kwota` równa się `odliczono`; doliczenie z wcześniejszych lat zużywa najpierw najstarszy rok.
    odliczenia: tuple[OdliczonoWRoku, ...]


@dataclass(frozen=True, slots=True)
class DaneDoliczeniaTermo:
    pozycje: tuple[KwotyDoliczeniaTermo, ...]


@dataclass(frozen=True, slots=True)
class ZwrotZabytku:
    rok_odliczenia: int
    zwrot_wydatkow: Decimal
    doliczono_poza_programem: Decimal


@dataclass(frozen=True, slots=True)
class ZgloszenieDoliczeniaZabytki:
    rok: int
    wspolnik_id: str | None
    wczesniejsze: WczesniejszeUlgi
    pozycje: tuple[ZwrotZabytku, ...]


@dataclass(frozen=True, slots=True)
class KwotyZwrotuZabytku:
    rok_odliczenia: int
    zwrot_wydatkow: Decimal
    odliczono: Decimal
    doliczono_wczesniej: Decimal


@dataclass(frozen=True, slots=True)
class DaneDoliczeniaZabytki:
    pozycje: tuple[KwotyZwrotuZabytku, ...]


@dataclass(frozen=True, slots=True)
class ZgloszenieEkspansja:
    rok: int
    wspolnik_id: str | None
    koszty: Decimal
    zwrocone_lub_odliczone: Decimal
    w_dochodzie_zwolnionym: Decimal
    udzial_licznik: int | None
    udzial_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DaneEkspansja:
    koszty: Decimal
    zwrocone_lub_odliczone: Decimal
    w_dochodzie_zwolnionym: Decimal
    udzial_licznik: int
    udzial_mianownik: int
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


@dataclass(frozen=True, slots=True)
class ZgloszenieWzrostu:
    rok: int
    wspolnik_id: str | None
    wczesniejsze: WczesniejszeUlgi
    przychody_bazowe: Decimal
    przychody_rok_pierwszy: Decimal
    przychody_rok_drugi: Decimal
    nowe_produkty_rok_pierwszy: bool
    nowe_produkty_rok_drugi: bool


@dataclass(frozen=True, slots=True)
class DaneWzrostu:
    przychody_bazowe: Decimal
    przychody_rok_pierwszy: Decimal
    przychody_rok_drugi: Decimal
    nowe_produkty_rok_pierwszy: bool
    nowe_produkty_rok_drugi: bool
    koniec_roku_bazowego: date
    odliczono: Decimal


class CelSponsoringu(Enum):
    SPORT = "sport"
    KULTURA = "kultura"
    NAUKA = "nauka"


@dataclass(frozen=True, slots=True)
class KosztSponsoringu:
    cel: CelSponsoringu
    kwota: Decimal
    zwrocone_lub_odliczone: Decimal
    umowa_z_uczelnia: bool | None


@dataclass(frozen=True, slots=True)
class ZgloszenieSponsoring:
    rok: int
    wspolnik_id: str | None
    zalozyciel_uczelni: bool
    pozycje: tuple[KosztSponsoringu, ...]
    udzial_licznik: int | None
    udzial_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DaneSponsoring:
    zalozyciel_uczelni: bool
    pozycje: tuple[KosztSponsoringu, ...]
    udzial_licznik: int
    udzial_mianownik: int
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal


class CelAsi(Enum):
    SPOLKA_ASI = "spolka_asi"
    SPOLKA_KAPITALOWA = "spolka_kapitalowa"


@dataclass(frozen=True, slots=True)
class NabycieAsi:
    cel: CelAsi
    dzien_nabycia: date
    wydatki: Decimal
    udzial_asi: Decimal | None
    dzien_osiagniecia_progu: date | None
    srodki_europejskie: bool
    umowa_inwestycyjna: bool
    bez_powiazan_2_lata: bool


@dataclass(frozen=True, slots=True)
class ZgloszenieAsi:
    rok: int
    wspolnik_id: str | None
    pozycje: tuple[NabycieAsi, ...]


@dataclass(frozen=True, slots=True)
class DaneAsi:
    # Ulga na ASI nie ma udziału wspólnika ani reszty, a limit bierze tylko dochód dostępny (art. 26hc ust. 1).
    pozycje: tuple[NabycieAsi, ...]
    dochod_dostepny: Decimal


@dataclass(frozen=True, slots=True)
class ZbycieAsi:
    dzien_nabycia: date
    dzien_zbycia: date
    odliczono_na_zbyte: Decimal


@dataclass(frozen=True, slots=True)
class ZgloszenieZbyciaAsi:
    rok: int
    wspolnik_id: str | None
    wczesniejsze: WczesniejszeUlgi
    pozycje: tuple[ZbycieAsi, ...]


@dataclass(frozen=True, slots=True)
class DaneZbyciaAsi:
    pozycje: tuple[ZbycieAsi, ...]


class TytulTerminala(Enum):
    ROZPOCZECIE = "rozpoczecie"
    PO_PROGRAMIE = "po_programie"
    ZWROT_VAT = "zwrot_vat"


class RozliczenieVat(Enum):
    MIESIECZNE = "miesieczne"
    KWARTALNE = "kwartalne"


@dataclass(frozen=True, slots=True)
class PokazZgloszenia:
    rok: int


@dataclass(frozen=True, slots=True)
class WierszListyZgloszen:
    # Czynne zgłoszenie na liście ulg za rok. Wspólnik to None przy działalności jednoosobowej.
    id: int
    rok: int
    ulga: RodzajUlgi
    rodzaj: RodzajZgloszenia
    wspolnik: str | None
    dzien_wpisu: date


@dataclass(frozen=True, slots=True)
class ListaZgloszen:
    wiersze: tuple[WierszListyZgloszen, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZgloszenieTerminal:
    rok: int
    wspolnik_id: str | None
    tytul: TytulTerminala
    wydatki: Decimal
    dzien_poczatku: date | None
    zwolniony_z_kasy: bool
    terminal_w_12_miesiacach: bool
    maly_podatnik: bool
    rozliczenie_vat: RozliczenieVat | None
    okresy_zwrotu: int | None
    udzial_licznik: int | None
    udzial_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DaneTerminal:
    tytul: TytulTerminala
    wydatki: Decimal
    dzien_poczatku: date | None
    zwolniony_z_kasy: bool
    terminal_w_12_miesiacach: bool
    maly_podatnik: bool
    rozliczenie_vat: RozliczenieVat | None
    okresy_zwrotu: int | None
    udzial_licznik: int
    udzial_mianownik: int
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


class Wielkosc(Enum):
    MIKRO_LUB_MALY = "mikro_lub_maly"
    CO_NAJMNIEJ_5_ETATOW = "co_najmniej_5_etatow"
    INNA = "inna"


@dataclass(frozen=True, slots=True)
class Zolnierz:
    pesel: str
    sluzba_od: date
    sluzba_do: date | None
    zatrudniony_od: date
    zatrudniony_do: date | None
    placa_co_najmniej_minimalna: bool
    wspolnik_spolki: bool


@dataclass(frozen=True, slots=True)
class ZgloszenieWot:
    rok: int
    wspolnik_id: str | None
    wielkosc: Wielkosc
    pozycje: tuple[Zolnierz, ...]
    udzial_licznik: int | None
    udzial_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DaneWot:
    wielkosc: Wielkosc
    pozycje: tuple[Zolnierz, ...]
    udzial_licznik: int
    udzial_mianownik: int
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


@dataclass(frozen=True, slots=True)
class ZgloszenieRobotyzacja:
    rok: int
    wspolnik_id: str | None
    koszty: Decimal
    koszty_wylaczone: Decimal
    zwrocone_lub_odliczone: Decimal
    w_dochodzie_zwolnionym: Decimal
    udzial_licznik: int | None
    udzial_mianownik: int | None


@dataclass(frozen=True, slots=True)
class DaneRobotyzacja:
    koszty: Decimal
    koszty_wylaczone: Decimal
    zwrocone_lub_odliczone: Decimal
    w_dochodzie_zwolnionym: Decimal
    udzial_licznik: int
    udzial_mianownik: int
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal
    reszty: tuple[ResztaUlgiZLat, ...]


@dataclass(frozen=True, slots=True)
class ZbycieRobota:
    dzien_zbycia: date
    koniec_amortyzacji: date
    rok_odliczenia: int
    odliczono_od_skladnika: Decimal


@dataclass(frozen=True, slots=True)
class ZgloszenieZbyciaRobota:
    rok: int
    wspolnik_id: str | None
    pozycje: tuple[ZbycieRobota, ...]


@dataclass(frozen=True, slots=True)
class DaneZbyciaRobota:
    pozycje: tuple[ZbycieRobota, ...]


# Wpis ulgi z roku rozliczonego poza programem: cała kwota i część już odliczona poza nim.
@dataclass(frozen=True, slots=True)
class WpiszHistorie:
    ulga: Ulga
    rok_powstania: int
    # Tylko termomodernizacja ma rok pierwszego wydatku, dla pozostałych ulg to None.
    rok_pierwszego_wydatku: int | None
    wspolnik_id: str | None
    kwota: Decimal
    # Ile z kwoty odliczono poza programem. Zero jest odpowiedzią, nie brakiem.
    odliczono: Decimal


@dataclass(frozen=True, slots=True)
class CofnijHistorie:
    ulga_kwota_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanaHistoria:
    ulga_kwota_id: int
    reszta: Decimal
    zdanie: str


type Zgloszenie = (
    ZgloszeniePrototyp
    | ZgloszenieTermo
    | ZgloszenieDoliczeniaTermo
    | ZgloszenieZabytki
    | ZgloszenieDoliczeniaZabytki
    | ZgloszenieEkspansja
    | ZgloszenieWzrostu
    | ZgloszenieSponsoring
    | ZgloszenieAsi
    | ZgloszenieZbyciaAsi
    | ZgloszenieTerminal
    | ZgloszenieWot
    | ZgloszenieRobotyzacja
    | ZgloszenieZbyciaRobota
)


@dataclass(frozen=True, slots=True)
class CofnijZgloszenie:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisaneZgloszenie:
    id: int
    zdanie: str
    uwagi: tuple[str, ...]


def rodzaj_i_ulga(z: Zgloszenie) -> tuple[RodzajZgloszenia, RodzajUlgi]:
    """Rodzaj zgłoszenia i ulga, jaką opisuje. Po nich wybiera się typ treści w bazie."""
    match z:
        case ZgloszeniePrototyp():
            return RodzajZgloszenia.ULGA, RodzajUlgi.PROTOTYP
        case ZgloszenieTermo():
            return RodzajZgloszenia.ULGA, RodzajUlgi.TERMOMODERNIZACJA
        case ZgloszenieDoliczeniaTermo():
            return RodzajZgloszenia.DOLICZENIE, RodzajUlgi.TERMOMODERNIZACJA
        case ZgloszenieZabytki():
            return RodzajZgloszenia.ULGA, RodzajUlgi.ZABYTKI
        case ZgloszenieDoliczeniaZabytki():
            return RodzajZgloszenia.DOLICZENIE, RodzajUlgi.ZABYTKI
        case ZgloszenieEkspansja():
            return RodzajZgloszenia.ULGA, RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW
        case ZgloszenieWzrostu():
            return RodzajZgloszenia.DOLICZENIE, RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW
        case ZgloszenieSponsoring():
            return RodzajZgloszenia.ULGA, RodzajUlgi.SPORT_KULTURA_NAUKA
        case ZgloszenieAsi():
            return RodzajZgloszenia.ULGA, RodzajUlgi.ASI
        case ZgloszenieZbyciaAsi():
            return RodzajZgloszenia.DOLICZENIE, RodzajUlgi.ASI
        case ZgloszenieTerminal():
            return RodzajZgloszenia.ULGA, RodzajUlgi.TERMINAL
        case ZgloszenieWot():
            return RodzajZgloszenia.ULGA, RodzajUlgi.WOT
        case ZgloszenieRobotyzacja():
            return RodzajZgloszenia.ULGA, RodzajUlgi.ROBOTYZACJA
        case ZgloszenieZbyciaRobota():
            return RodzajZgloszenia.DOLICZENIE, RodzajUlgi.ROBOTYZACJA
        case _:
            assert_never(z)


def typ_tresci(rodzaj: RodzajZgloszenia, ulga: RodzajUlgi) -> type[Zgloszenie]:
    """Typ treści zgłoszenia zapisanej w bazie dla pary rodzaju i ulgi. Doliczenia nie istnieją dla każdej ulgi."""
    match rodzaj:
        case RodzajZgloszenia.ULGA:
            match ulga:
                case RodzajUlgi.PROTOTYP:
                    return ZgloszeniePrototyp
                case RodzajUlgi.TERMOMODERNIZACJA:
                    return ZgloszenieTermo
                case RodzajUlgi.ZABYTKI:
                    return ZgloszenieZabytki
                case RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW:
                    return ZgloszenieEkspansja
                case RodzajUlgi.SPORT_KULTURA_NAUKA:
                    return ZgloszenieSponsoring
                case RodzajUlgi.ASI:
                    return ZgloszenieAsi
                case RodzajUlgi.TERMINAL:
                    return ZgloszenieTerminal
                case RodzajUlgi.WOT:
                    return ZgloszenieWot
                case RodzajUlgi.ROBOTYZACJA:
                    return ZgloszenieRobotyzacja
                case _:
                    assert_never(ulga)
        case RodzajZgloszenia.DOLICZENIE:
            match ulga:
                case RodzajUlgi.TERMOMODERNIZACJA:
                    return ZgloszenieDoliczeniaTermo
                case RodzajUlgi.ZABYTKI:
                    return ZgloszenieDoliczeniaZabytki
                case RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW:
                    return ZgloszenieWzrostu
                case RodzajUlgi.ASI:
                    return ZgloszenieZbyciaAsi
                case RodzajUlgi.ROBOTYZACJA:
                    return ZgloszenieZbyciaRobota
                case RodzajUlgi.PROTOTYP | RodzajUlgi.SPORT_KULTURA_NAUKA | RodzajUlgi.TERMINAL | RodzajUlgi.WOT:
                    raise ValueError(f"Ulga {ulga.value} nie ma doliczenia.")
                case _:
                    assert_never(ulga)
        case _:
            assert_never(rodzaj)
