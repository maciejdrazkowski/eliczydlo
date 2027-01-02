"""Dane modułu rdzen: założenie firmy, aktualizacja bazy i kopie ksiąg."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum, StrEnum, auto

from eliczydlo.moduly.rdzen.dane_wysylka_plikow import WynikWysylkiPlikow
from eliczydlo.silnik.firma import Forma, Ksiega, StatusVat
from eliczydlo.silnik.odmowa import OpisOdmowy


class OpodatkowanieNowejFirmy(Enum):
    """Opodatkowanie wybierane przy zakładaniu firmy. Karta podatkowa jest odrzucana, nie zakładana."""

    SKALA = auto()
    LINIOWY = auto()
    RYCZALT = auto()
    CIT = auto()
    CIT_ESTONSKI = auto()
    U_WSPOLNIKOW = auto()
    KARTA = auto()


# Etykiety opodatkowań dla ekranu i odmów usługi. Leżą w danych, bo usługa nie importuje warstwy operacji.
NAZWY_OPODATKOWANIA: tuple[tuple[OpodatkowanieNowejFirmy, str], ...] = (
    (OpodatkowanieNowejFirmy.SKALA, "Skala podatkowa"),
    (OpodatkowanieNowejFirmy.LINIOWY, "Podatek liniowy"),
    (OpodatkowanieNowejFirmy.RYCZALT, "Ryczałt"),
    (OpodatkowanieNowejFirmy.CIT, "CIT"),
    (OpodatkowanieNowejFirmy.CIT_ESTONSKI, "CIT estoński"),
    (OpodatkowanieNowejFirmy.U_WSPOLNIKOW, "U wspólników"),
    (OpodatkowanieNowejFirmy.KARTA, "Karta podatkowa"),
)


class StatusCit(Enum):
    """Status podatnika CIT zwykłego. Zapisywany w `profil_cit.status`, program go nie zgaduje."""

    MALY = auto()
    ROZPOCZYNAJACY = auto()
    POZOSTALY = auto()


class ZaliczkiCit(Enum):
    """Sposób wpłacania zaliczek CIT zwykłego. Zapisywany w `profil_cit.zaliczki`."""

    MIESIECZNE = auto()
    KWARTALNE = auto()


@dataclass(frozen=True, slots=True)
class ZalozFirme:
    nip: str
    nazwa: str
    forma: Forma
    opodatkowanie: OpodatkowanieNowejFirmy
    vat: StatusVat
    data_rozpoczecia: date
    katalog: str
    # Wybór księgi. Spółka cywilna musi go mieć, a dla pozostałych brak znaczy księgę domyślną zestawu.
    ksiega: Ksiega | None = None
    # Status i zaliczki wymaga tylko zwykły CIT. Brak odpowiedzi to odmowa, bez wartości domyślnej.
    status_cit: StatusCit | None = None
    zaliczki_cit: ZaliczkiCit | None = None


@dataclass(frozen=True, slots=True)
class ZalozonaFirma:
    nip: str
    config: str


@dataclass(frozen=True, slots=True)
class AktualizujBaze:
    """Bez pól: baza bierze się z configu programu."""


@dataclass(frozen=True, slots=True)
class WynikAktualizacji:
    migracje: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZrobKopie:
    raz_dziennie: bool = False


@dataclass(frozen=True, slots=True)
class WyslijKopie:
    """Puste `kopia_id` robi nową kopię. `raz_dziennie` wysyła dzisiejszą udaną kopię, jeśli jest."""

    kopia_id: int | None = None
    raz_dziennie: bool = False


@dataclass(frozen=True, slots=True)
class WynikWysylkiKopii:
    nazwa: str
    cele: tuple[str, ...]
    skasowane: tuple[str, ...]
    uwagi: tuple[str, ...]
    # Pliki są `None`, gdy wysyłka ich nie objęła (podane `kopia_id`), a `pliki_odmowa` gdy się nie udały.
    pliki: WynikWysylkiPlikow | None = None
    pliki_odmowa: OpisOdmowy | None = None


@dataclass(frozen=True, slots=True)
class UstawSkroty:
    """Włącza albo wyłącza skróty jednoznakowe strony. Wybór trzyma się w `okno.toml` tego komputera."""

    wlaczone: bool


@dataclass(frozen=True, slots=True)
class WynikSkrotow:
    wlaczone: bool


class Motyw(Enum):
    """Wygląd strony. `SYSTEMOWY` idzie za ustawieniem komputera. Brak klucza w `okno.toml` znaczy to samo."""

    SYSTEMOWY = "systemowy"
    JASNY = "jasny"
    CIEMNY = "ciemny"


@dataclass(frozen=True, slots=True)
class UstawMotyw:
    """Wybiera wygląd strony. Wybór trzyma się w `okno.toml` tego komputera."""

    motyw: Motyw


@dataclass(frozen=True, slots=True)
class WynikMotywu:
    motyw: Motyw


class RodzajKopii(StrEnum):
    # Wartości są równe ograniczeniom CHECK w tabeli kopia_zapasowa.
    ZRZUT = "zrzut"
    INTEGRALNOSC = "integralnosc"
    ODTWORZENIE = "odtworzenie"
    WYSYLKA = "wysylka"


@dataclass(frozen=True, slots=True)
class WpisKopii:
    id: int
    rodzaj: RodzajKopii
    udane: bool
    nazwa_pliku: str | None
    sha256: str | None
    rozmiar: int | None
    lokalizacja: str | None
    szczegoly: str | None
    wykonano: datetime
