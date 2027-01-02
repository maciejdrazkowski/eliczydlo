"""Zamrożone typy widoku. Zawierają gotowe napisy, bez arytmetyki i bez baz."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.silnik.odmowa import OpisOdmowy


class RodzajCzynnosci(Enum):
    # GET; POST bez zapisu; POST z id_polecenia; POST bez HTMX, odpowiedź jest plikiem; window.print()
    ODSYLACZ = auto()
    ODCZYT = auto()
    ZAPIS = auto()
    POBRANIE = auto()
    DRUK = auto()


@dataclass(frozen=True, slots=True)
class Czynnosc:
    etykieta: str
    adres: str
    rodzaj: RodzajCzynnosci = RodzajCzynnosci.ODSYLACZ
    id_polecenia: str = ""
    # Nazwa, pod jaką przeglądarka zapisze pobranie z serwera (atrybut download odnośnika)
    nazwa_pobrania: str = ""
    pola: tuple[tuple[str, str], ...] = ()
    formularz: str = ""
    # Klawisz skrótu wyświetlany na przycisku; suma kontrolna podglądu idzie w polu, nie tutaj
    skrot: str = ""
    # Niepusty powód blokuje czynność, a powód stoi obok niej
    powod: str = ""

    def __post_init__(self) -> None:
        if self.id_polecenia and self.rodzaj is not RodzajCzynnosci.ZAPIS:
            raise ValueError(f"Czynność „{self.etykieta}” ma id_polecenia, a nie jest zapisem.")
        # Zablokowany zapis nie wysyła formularza, więc nie potrzebuje id ani formularza
        if self.rodzaj is RodzajCzynnosci.ZAPIS and not self.powod and not (self.id_polecenia and self.formularz):
            raise ValueError(f"Zapis „{self.etykieta}” wymaga id_polecenia i formularza albo powodu.")


@dataclass(frozen=True, slots=True)
class PozycjaMenu:
    etykieta: str
    adres: str
    czeka: str = ""
    aktywna: bool = False
    # Niepusty powód blokuje pozycję i pokazuje, dlaczego jest niedostępna
    powod: str = ""
    # Nazwa ikony z `ikony.svg`; pusta, gdy pozycja nie ma ikony
    ikona: str = ""


@dataclass(frozen=True, slots=True)
class PozycjaWyboru:
    # Wiersz listy z przyciskiem wysyłki: etykieta na przycisku, adres POST i opis obok
    etykieta: str
    adres: str
    opis: str = ""


@dataclass(frozen=True, slots=True)
class GrupaMenu:
    nazwa: str
    pozycje: tuple[PozycjaMenu, ...]


@dataclass(frozen=True, slots=True)
class Rama:
    firma: str = ""
    adres_firm: str = ""
    nip: str = ""
    okres: str = ""
    adres_okresow: str = ""
    poprzedni: str = ""
    nastepny: str = ""
    # Działy na górnym pasku, sekcje otwartego działu i sekcje strony Więcej
    dzialy: tuple[PozycjaMenu, ...] = ()
    w_dziale: tuple[GrupaMenu, ...] = ()
    wiecej: tuple[GrupaMenu, ...] = ()
    # Wybór człowieka: "systemowy", "jasny" albo "ciemny"
    motyw: str = "systemowy"
    znajdz: str = ""
    stan_danych: str = ""
    wersja: str = ""
    srodowisko_testowe: bool = False
    tylko_odczyt: str = ""
    skroty: bool = True
    zakoncz: Czynnosc | None = None
    alarm: str = ""
    # Pasek nowszej wersji programu, pusty bez nowszej wersji albo bez sprawdzenia przy starcie
    aktualizacja: str = ""
    # Pełna sesja: odsyłacz Więcej i jego strona mają sens tylko przy zalogowanym użytkowniku
    zalogowana: bool = False


class Ton(Enum):
    ZWYKLY = auto()
    UWAGA = auto()
    BLAD = auto()


class RodzajKolumny(Enum):
    TEKST = auto()
    DATA = auto()
    KWOTA = auto()
    LICZBA = auto()
    STAN = auto()


class RodzajPola(Enum):
    TEKST = auto()
    DLUGI_TEKST = auto()
    DATA = auto()
    MIESIAC = auto()
    KWOTA = auto()
    LICZBA = auto()
    WYBOR = auto()
    LISTA = auto()
    TAK_NIE = auto()
    PLIK = auto()
    PODPOWIEDZ = auto()


class Szerokosc(Enum):
    # Szerokość w pikselach: XS 96, S 144, M 240; L zajmuje resztę miejsca
    XS = auto()
    S = auto()
    M = auto()
    L = auto()


class Zgoda(Enum):
    # Pole zaznaczane w wierszu tabeli
    BRAK = auto()
    PUSTA = auto()
    ZAZNACZONA = auto()


class StanWysylki(Enum):
    W_TOKU = auto()
    PRZYJETE = auto()
    ODRZUCONE = auto()
    NIEZNANE = auto()
    NIEWYSLANE = auto()
    BEZ_WYSYLKI = auto()


class Odbiorca(Enum):
    KSEF = "KSeF"
    ZUS = "ZUS"
    URZAD = "Urząd skarbowy"
    EMAIL = "Serwer poczty"


# Tabela na ekranie mieści 6 kolumn, a szersze dane idą do zestawienia z własnym przewijaniem
_MAX_KOLUMN_TABELI = 6


@dataclass(frozen=True, slots=True)
class Para:
    etykieta: str
    wartosc: str
    dawniej: str = ""
    kopiuj: str = ""
    adres: str = ""


@dataclass(frozen=True, slots=True)
class Brak:
    # Odsyłacz do pola o tym kluczu
    etykieta: str
    klucz: str


@dataclass(frozen=True, slots=True)
class PrzepisWidoku:
    nazwa: str
    tresc: str = ""
    stan_prawny: str = ""


@dataclass(frozen=True, slots=True)
class Komunikat:
    ton: Ton
    co_sie_stalo: str
    co_dalej: str = ""
    czynnosc: Czynnosc | None = None
    kod: str = ""
    przepisy: tuple[PrzepisWidoku, ...] = ()
    pola: tuple[Brak, ...] = ()

    def __post_init__(self) -> None:
        # Błąd bez wskazania, co zrobić dalej, zostawiłby użytkownika w ślepym zaułku
        if self.ton is Ton.BLAD and not self.co_dalej:
            raise ValueError(f"Komunikat o błędzie „{self.co_sie_stalo}” nie mówi, co dalej.")


@dataclass(frozen=True, slots=True)
class Komorka:
    tekst: str
    podtekst: str = ""
    ton: Ton = Ton.ZWYKLY
    adres: str = ""


@dataclass(frozen=True, slots=True)
class Kolumna:
    klucz: str
    naglowek: str
    rodzaj: RodzajKolumny = RodzajKolumny.TEKST
    drugorzedna: bool = False


@dataclass(frozen=True, slots=True)
class Wiersz:
    id: str
    adres: str
    komorki: tuple[Komorka, ...]
    grupa: str = ""
    poziom: int = 0
    zgoda: Zgoda = Zgoda.BRAK
    kod: str = ""
    wybrany: bool = False


@dataclass(frozen=True, slots=True)
class Grupa:
    klucz: str
    nazwa: str
    liczba: int
    opis: str = ""
    nadrzedna: str = ""
    zwinieta: bool = False


@dataclass(frozen=True, slots=True)
class Filtr:
    etykieta: str
    liczba: int
    adres: str
    aktywny: bool = False


@dataclass(frozen=True, slots=True)
class Szukanie:
    adres: str
    etykieta: str
    wartosc: str = ""
    pola: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ZgodyTabeli:
    # Pusty formularz o tym id; pola zgody w wierszach mają atrybut form
    id: str
    przyjmij: Czynnosc
    przelicz: str = ""
    nazwa: str = "zgoda"


@dataclass(frozen=True, slots=True)
class Pusto:
    zdanie: str
    czynnosc: Czynnosc | None = None


def _sprawdz_komorki(kolumny: tuple[Kolumna, ...], wiersze: tuple[Wiersz, ...], suma: tuple[Komorka, ...]) -> None:
    for wiersz in wiersze:
        if len(wiersz.komorki) != len(kolumny):
            raise ValueError(f"Wiersz {wiersz.id} ma {len(wiersz.komorki)} komórek, a kolumn jest {len(kolumny)}.")
    # Pusta suma znaczy brak sumy, więc sprawdzana jest tylko podana
    if suma and len(suma) != len(kolumny):
        raise ValueError(f"Suma ma {len(suma)} komórek, a kolumn jest {len(kolumny)}.")


@dataclass(frozen=True, slots=True)
class Tabela:
    id: str
    podpis: str
    kolumny: tuple[Kolumna, ...]
    wiersze: tuple[Wiersz, ...]
    pusto: Pusto
    grupy: tuple[Grupa, ...] = ()
    filtry: tuple[Filtr, ...] = ()
    szukanie: Szukanie | None = None
    zgody: ZgodyTabeli | None = None
    nastepne: str = ""
    suma: tuple[Komorka, ...] = ()
    # Z panelem odsyłacz wiersza ładuje panel, więc strzałki mogą iść za wierszem; bez panelu odsyłacz to zwykły adres
    panel: bool = False

    def __post_init__(self) -> None:
        if len(self.kolumny) > _MAX_KOLUMN_TABELI:
            raise ValueError(f"Tabela {self.id} ma {len(self.kolumny)} kolumn, a najwięcej jest {_MAX_KOLUMN_TABELI}.")
        _sprawdz_komorki(self.kolumny, self.wiersze, self.suma)
        for wiersz in self.wiersze:
            if wiersz.zgoda is Zgoda.BRAK:
                continue
            if self.zgody is None:
                raise ValueError(f"Wiersz {wiersz.id} ma zgodę, a tabela {self.id} nie ma zgód.")
            # Zgoda z nazwą „zgoda” idzie do usługi z kodem wiersza, więc bez kodu nie ma co wysłać
            if self.zgody.nazwa == "zgoda" and not wiersz.kod:
                raise ValueError(f"Zgoda wiersza {wiersz.id} wymaga kodu.")


@dataclass(frozen=True, slots=True)
class Zestawienie:
    id: str
    podpis: str
    kolumny: tuple[Kolumna, ...]
    wiersze: tuple[Wiersz, ...]
    pusto: Pusto
    suma: tuple[Komorka, ...] = ()
    nastepne: str = ""

    def __post_init__(self) -> None:
        _sprawdz_komorki(self.kolumny, self.wiersze, self.suma)
        if any(wiersz.zgoda is not Zgoda.BRAK for wiersz in self.wiersze):
            raise ValueError(f"Zestawienie {self.id} nie ma zgód w wierszach.")


def rozbij_miesiac(tekst: str) -> tuple[str, str]:
    # Zapis RRRR-MM dzieli się na rok i miesiąc po ostatnim myślniku, a rok zostaje taki, jaki był, także zły
    if "-" not in tekst:
        return tekst, ""
    rok, _, miesiac = tekst.rpartition("-")
    return rok, miesiac


@dataclass(frozen=True, slots=True)
class Pole:
    klucz: str
    etykieta: str
    rodzaj: RodzajPola
    wartosc: str = ""
    podpowiedz: str = ""
    opcjonalne: bool = False
    blad: str = ""
    wybory: tuple[tuple[str, str], ...] = ()
    klucz_wyboru: str = ""
    wybrane: str = ""
    # Pole miesiąca: rok i miesiąc wypełnia `__post_init__` z wartości, więc każde takie pole ma je tak samo
    rok: str = ""
    miesiac: str = ""
    szerokosc: Szerokosc = Szerokosc.M
    odswieza: bool = False
    # Klucz kotwicy i błędu, gdy ta sama nazwa pola stoi na stronie drugi raz; pusty znaczy klucz
    identyfikator: str = ""
    # Tekst pustej opcji listy
    pusty: str = "wybierz"
    # Atrybuty wpisu pola tekstowego: przykład w pustym polu, podpowiedź przeglądarki, klawiatura na telefonie
    placeholder: str = ""
    autouzupelnianie: str = ""
    tryb_wpisu: str = ""

    def __post_init__(self) -> None:
        if self.rodzaj is RodzajPola.PODPOWIEDZ and not self.klucz_wyboru:
            raise ValueError(f"Podpowiedź {self.klucz} nie ma klucz_wyboru.")
        if self.rodzaj is RodzajPola.MIESIAC and not (self.rok or self.miesiac):
            rok, miesiac = rozbij_miesiac(self.wartosc)
            object.__setattr__(self, "rok", rok)
            object.__setattr__(self, "miesiac", miesiac)


@dataclass(frozen=True, slots=True)
class Sekcja:
    tytul: str
    pola: tuple[Pole, ...]
    zwinieta: bool = False

    def __post_init__(self) -> None:
        if not self.zwinieta:
            return
        # Zwinięta sekcja ukrywa pola, więc błąd albo puste pole wymagane zostałyby niezauważone
        if any(pole.blad for pole in self.pola):
            raise ValueError(f"Zwinięta sekcja „{self.tytul}” ma pole z błędem.")
        if any(not pole.opcjonalne and not pole.wartosc for pole in self.pola):
            raise ValueError(f"Zwinięta sekcja „{self.tytul}” ma puste pole wymagane.")


@dataclass(frozen=True, slots=True)
class WierszPol:
    pola: tuple[Pole, ...]
    druga_linia: tuple[Pole, ...] = ()


def _uklad_pol(pola: tuple[Pole, ...]) -> tuple[tuple[str, RodzajPola], ...]:
    return tuple((pole.klucz.rpartition(".")[2], pole.rodzaj) for pole in pola)


def _klucz_w_wierszu(klucz: str, tabela: str, nr: int) -> bool:
    prefiks = f"{tabela}.{nr}."
    return klucz.startswith(prefiks) and len(klucz) > len(prefiks) and "." not in klucz[len(prefiks) :]


@dataclass(frozen=True, slots=True)
class TabelaPol:
    klucz: str
    tytul: str
    wiersze: tuple[WierszPol, ...]
    dodaj: str
    blad: str = ""

    def __post_init__(self) -> None:
        if not self.wiersze:
            raise ValueError(f"Tabela pól {self.klucz} nie ma wierszy.")
        uklad = (_uklad_pol(self.wiersze[0].pola), _uklad_pol(self.wiersze[0].druga_linia))
        for nr, wiersz in enumerate(self.wiersze):
            for pole in (*wiersz.pola, *wiersz.druga_linia):
                # Klucz wiersza wskazuje wiersz w odmowie, np. `pozycje.1.cena`
                if not _klucz_w_wierszu(pole.klucz, self.klucz, nr):
                    raise ValueError(f"Pole {pole.klucz} ma mieć klucz {self.klucz}.{nr}.<pole>.")
            if (_uklad_pol(wiersz.pola), _uklad_pol(wiersz.druga_linia)) != uklad:
                raise ValueError(f"Wiersz {nr} tabeli {self.klucz} ma inny układ pól.")


@dataclass(frozen=True, slots=True)
class WymaganaZgoda:
    klucz: str
    ostrzezenie: str
    tresc: str
    przepisy: tuple[PrzepisWidoku, ...] = ()
    zaznaczona: bool = False
    blad: str = ""


@dataclass(frozen=True, slots=True)
class Szkic:
    adres: str
    id_polecenia: str
    pola: tuple[tuple[str, str], ...] = ()
    zdanie: str = ""


@dataclass(frozen=True, slots=True)
class Formularz:
    id: str
    zapis: Czynnosc
    czesci: tuple[Sekcja | TabelaPol, ...]
    przelicz: str = ""
    zgody: tuple[WymaganaZgoda, ...] = ()
    szkic: Szkic | None = None
    wroc: str = ""
    # False: przycisk zapisu stoi w pasku
    przycisk: bool = True
    # Niepusty napis dodaje przycisk, który wysyła formularz na `przelicz` bez zapisu, także bez JavaScriptu
    przelicz_etykieta: str = ""

    def __post_init__(self) -> None:
        # Przyciski Usuń i Dodaj wysyłają na `przelicz`, więc tabela bez niego wysłałaby zapis
        if not self.przelicz and any(isinstance(czesc, TabelaPol) for czesc in self.czesci):
            raise ValueError(f"Formularz {self.id} ma tabelę pól, a nie ma adresu przelicz.")

    @property
    def ma_plik(self) -> bool:
        # Przeglądarka wysyła plik tylko w formularzu multipart, więc bez tego typu pole pliku jest puste
        return any(pole.rodzaj is RodzajPola.PLIK for pole in _pola_formularza(self.czesci))


def _pola_formularza(czesci: tuple[Sekcja | TabelaPol, ...]) -> tuple[Pole, ...]:
    wynik: list[Pole] = []
    for czesc in czesci:
        if isinstance(czesc, TabelaPol):
            for wiersz in czesc.wiersze:
                wynik.extend(wiersz.pola)
                wynik.extend(wiersz.druga_linia)
        else:
            wynik.extend(czesc.pola)
    return tuple(wynik)


@dataclass(frozen=True, slots=True)
class Podsumowanie:
    tytul: str
    kwoty: tuple[Para, ...]
    braki: tuple[Brak, ...] = ()
    zdanie: str = ""


@dataclass(frozen=True, slots=True)
class PasekDzialan:
    glowna: Czynnosc | None
    zdanie: str = ""
    powod_blokady: str = ""
    pozostale: tuple[Czynnosc, ...] = ()
    kwoty: tuple[Para, ...] = ()

    def __post_init__(self) -> None:
        # Bez czynności głównej pasek musi powiedzieć, dlaczego jej nie ma
        if self.glowna is None and not self.zdanie and not self.powod_blokady:
            raise ValueError("Pasek bez czynności głównej ma zdanie albo powód blokady.")


@dataclass(frozen=True, slots=True)
class CzescDanych:
    tytul: str
    dane: tuple[Para, ...] = ()
    tabela: Tabela | None = None
    zmien: Czynnosc | None = None


@dataclass(frozen=True, slots=True)
class Potwierdzenie:
    pytanie: str
    czesci: tuple[CzescDanych, ...]
    skutki: tuple[str, ...]
    wykonaj: Czynnosc
    wroc: Czynnosc
    odsylacze: tuple[Czynnosc, ...] = ()
    przepisz: str = ""

    def __post_init__(self) -> None:
        if not self.skutki:
            raise ValueError(f"Potwierdzenie „{self.pytanie}” nie mówi o skutkach.")
        # Skrót podglądu to suma kontrolna w polu wykonania, a nie klawisz, więc sprawdza się pole, nie `Czynnosc.skrot`
        if self.wykonaj.pola and not dict(self.wykonaj.pola).get("skrot_podgladu"):
            raise ValueError("Czynność z polami potwierdzenia wymaga skrótu podglądu.")


@dataclass(frozen=True, slots=True)
class WynikWysylki:
    stan: StanWysylki
    odbiorca: Odbiorca
    co: str
    dane: tuple[Para, ...] = ()
    powod: OpisOdmowy | None = None
    popraw: Czynnosc | None = None
    sprawdz: Czynnosc | None = None
    dalej: Czynnosc | None = None
    odsylacze: tuple[Czynnosc, ...] = ()
    odswiez: str = ""

    def __post_init__(self) -> None:
        if self.stan is StanWysylki.W_TOKU and not self.odswiez:
            raise ValueError("Wysyłka w toku wymaga adresu odświeżenia.")
        # Nieznany wynik nie ma poprawy, bo poprawa zakładałaby odrzucenie
        if self.stan is StanWysylki.NIEZNANE and (self.sprawdz is None or self.popraw is not None):
            raise ValueError("Wynik nieznany wymaga sprawdzenia i nie może mieć poprawy.")
        if self.stan in (StanWysylki.ODRZUCONE, StanWysylki.NIEWYSLANE) and self.powod is None:
            raise ValueError(f"Wysyłka {self.stan.name} wymaga powodu.")


@dataclass(frozen=True, slots=True)
class WariantWidoku:
    kod: str
    nazwa: str
    skutki: tuple[Para, ...]
    odmowa: str = ""
    wybrany: bool = False


@dataclass(frozen=True, slots=True)
class Warianty:
    id: str
    pytanie: str
    warianty: tuple[WariantWidoku, ...]
    zapis: Czynnosc
    stan_prawny: date
    pola: tuple[Pole, ...] = ()

    def __post_init__(self) -> None:
        # Jeden wariant nie jest wyborem, więc pytanie o wariant nie ma sensu
        if len(self.warianty) < 2:
            raise ValueError(f"Pytanie {self.id} ma {len(self.warianty)} wariant, a potrzeba co najmniej dwóch.")


@dataclass(frozen=True, slots=True)
class UstalenieWidoku:
    nazwa: str
    wartosc: str
    opis: str
    przepisy: tuple[PrzepisWidoku, ...] = ()


@dataclass(frozen=True, slots=True)
class SladWidoku:
    klucz: str
    nazwa: str
    wartosc: str
    wzor: str = ""
    skladniki: tuple[SladWidoku, ...] = ()
    przepisy: tuple[PrzepisWidoku, ...] = ()
    ustalenia: tuple[UstalenieWidoku, ...] = ()
