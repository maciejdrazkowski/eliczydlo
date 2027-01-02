"""Dane PCC: rodzaje czynności, wejścia reguł, polecenia, wyniki i podglądy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc


# Wartości ustalenia „platnik” zapisywane w śladzie. Reguły je ustawiają, a usługa po nich rozpoznaje płatnika, więc tekst jest tylko tutaj.
PLATNIK_NOTARIUSZ = "notariusz"
PLATNIK_WSPOLNICY = "wspólnicy solidarnie"


class Rodzaj(Enum):
    ZAKUP_OD_OSOBY_PRYWATNEJ = auto()
    POZYCZKA_ZACIAGNIETA = auto()
    POZYCZKA_UDZIELONA = auto()
    UMOWA_SPOLKI = auto()
    ZMIANA_UMOWY_SPOLKI = auto()
    POZYCZKA_UJAWNIONA = auto()


class Pozyczkodawca(Enum):
    WSPOLNIK = auto()
    I_GRUPA = auto()
    INNY = auto()
    # Pożyczka opodatkowana VAT albo z VAT zwolniona, PCC nie dotyczy.
    PODATNIK_VAT = auto()


class FormaUmowy(Enum):
    S24 = auto()
    AKT_NOTARIALNY = auto()
    PISEMNA = auto()


class RodzajZmiany(Enum):
    WKLAD = auto()
    PODWYZSZENIE_KAPITALU = auto()
    DOPLATA = auto()
    UZYWANIE_NIEODPLATNE = auto()


class CzasUzywania(Enum):
    OKRESLONY = auto()
    NIEOKRESLONY_10_LAT = auto()
    # Rozliczenie w miarę wykonywania umowy program jeszcze nie prowadzi, więc podstawy nie da się ustalić.
    NIEOKRESLONY_W_MIARE = auto()


class DeklaracjaRodziny(Enum):
    # Stan PCC-3 przy pożyczce od najbliższej rodziny, bez aktu notarialnego.
    ZLOZONA_W_TERMINIE = auto()
    DO_ZLOZENIA = auto()
    PO_TERMINIE = auto()


@dataclass(frozen=True, slots=True)
class DaneMajatku:
    rzeczy: Decimal
    prawa: Decimal


@dataclass(frozen=True, slots=True)
class DanePcc:
    # Rodzaj wybiera regułę i do rachunku nie wchodzi.
    rodzaj: Rodzaj
    wartosc: Decimal
    pozyczkodawca: Pozyczkodawca | None = None
    oprocentowana: bool | None = None
    forma_umowy: FormaUmowy | None = None
    oplaty: Decimal | None = None
    rodzaj_zmiany: RodzajZmiany | None = None
    czas_uzywania: CzasUzywania | None = None
    czesc_zwolniona: Decimal | None = None
    dzien_umowy: date | None = None
    wczesniej_od_tej_osoby: Decimal | None = None
    akt_notarialny: bool | None = None
    osoba_z_art_4a: bool | None = None
    pieniadze_na_rachunek: bool | None = None
    deklaracja: DeklaracjaRodziny | None = None
    # Cały podatek zapłacono przed powołaniem się na pożyczkę. Brak odpowiedzi to odmowa, bo od tego zależy 20 % (art. 7 ust. 5 pkt 1).
    podatek_zaplacony: bool | None = None
    # Dotychczasowa umowa przewiduje podwyższenie (maksymalną wysokość i termin, art. 257 § 3 KSH). Pytanie tylko przy podwyższeniu w formie pisemnej.
    przewidziane_w_umowie: bool | None = None


@dataclass(frozen=True, slots=True)
class ZapiszCzynnosc:
    rodzaj: Rodzaj
    dzien: date
    wartosc: Decimal
    pozyczkodawca: Pozyczkodawca | None = None
    oprocentowana: bool | None = None
    forma_umowy: FormaUmowy | None = None
    oplaty: Decimal | None = None
    rodzaj_zmiany: RodzajZmiany | None = None
    czas_uzywania: CzasUzywania | None = None
    czesc_zwolniona: Decimal | None = None
    dzien_umowy: date | None = None
    wczesniej_od_tej_osoby: Decimal | None = None
    akt_notarialny: bool | None = None
    osoba_z_art_4a: bool | None = None
    pieniadze_na_rachunek: bool | None = None
    deklaracja: DeklaracjaRodziny | None = None
    podatek_zaplacony: bool | None = None
    # Dotychczasowa umowa przewiduje podwyższenie (maksymalną wysokość i termin, art. 257 § 3 KSH). Pytanie tylko przy podwyższeniu w formie pisemnej.
    przewidziane_w_umowie: bool | None = None

    def dane(self) -> DanePcc:
        return DanePcc(
            self.rodzaj,
            self.wartosc,
            pozyczkodawca=self.pozyczkodawca,
            oprocentowana=self.oprocentowana,
            forma_umowy=self.forma_umowy,
            oplaty=self.oplaty,
            rodzaj_zmiany=self.rodzaj_zmiany,
            czas_uzywania=self.czas_uzywania,
            czesc_zwolniona=self.czesc_zwolniona,
            dzien_umowy=self.dzien_umowy,
            wczesniej_od_tej_osoby=self.wczesniej_od_tej_osoby,
            akt_notarialny=self.akt_notarialny,
            osoba_z_art_4a=self.osoba_z_art_4a,
            pieniadze_na_rachunek=self.pieniadze_na_rachunek,
            deklaracja=self.deklaracja,
            podatek_zaplacony=self.podatek_zaplacony,
            przewidziane_w_umowie=self.przewidziane_w_umowie,
        )


@dataclass(frozen=True, slots=True)
class WycofajCzynnosc:
    czynnosc_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class Czynnosc:
    id: int
    dzien: date
    dane: DanePcc
    # Czynność przeniesiona ze starego programu nie ma śladu, więc podatek i termin są puste.
    podatek: Decimal | None
    termin: Termin | None
    obliczenie: Obliczenie | None
    # Zdanie w kolumnie podatku listy. Czynność przeniesiona ma je zawsze, a policzona nie ma go wcale.
    zdanie_o_podatku: str | None = None
    # Kolumna terminu i zdanie zapisu: data zapłaty, tekst „pobiera notariusz” albo pusto.
    termin_tekst: str = ""
    # Kolumny „Zapłacono” i „Zostało” listy. Lista je wypełnia, a `None` znaczy, że reszty nie ustalono.
    zaplacono: Decimal | None = None
    zostalo: Decimal | None = None

    # Lista czynności czyta rodzaj z pola rejestru, a ten leży w danych czynności.
    @property
    def rodzaj(self) -> Rodzaj:
        return self.dane.rodzaj


@dataclass(frozen=True, slots=True)
class WynikCzynnosci:
    # Numer potrzebny do cofnięcia: rejestr czyta pole `id` z wyniku zapisu.
    id: int
    czynnosc: Czynnosc
    zdanie: str


@dataclass(frozen=True, slots=True)
class PodgladCzynnosci:
    dzien: date
    dane: DanePcc
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class ListaCzynnosci:
    # Wynik listy niesie `wiersze`, tak jak każdy WynikLista (operacje/deklaracja.py), żeby strona i CLI go czytały tak samo.
    wiersze: tuple[Czynnosc, ...]
    # Strona i CLI czytają uwagi listy, więc każda lista je ma, nawet pusta.
    uwagi: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RodzajDostepny:
    rodzaj: Rodzaj
    dostepnosc: Dostepnosc


@dataclass(frozen=True, slots=True)
class CzynnoscMiesiaca:
    czynnosc_id: int
    dzien: date
    podatek: Decimal


@dataclass(frozen=True, slots=True)
class DaneZbiorczej:
    czynnosci: tuple[CzynnoscMiesiaca, ...]


@dataclass(frozen=True, slots=True)
class WybierzZbiorcza:
    rok: int
    miesiac: int


@dataclass(frozen=True, slots=True)
class CofnijZbiorcza:
    rok: int
    miesiac: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikZbiorczej:
    obliczenie: Obliczenie
    zdanie: str


@dataclass(frozen=True, slots=True)
class PodgladZbiorczej:
    czynnosci: tuple[Czynnosc, ...]
    obliczenie: Obliczenie
