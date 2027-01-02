"""Porty: wejścia do świata zewnętrznego (sieć, dysk). Silnik nie zna żadnego portu sam.

Każdy port ma tu `Protocol`, pole w `Porty` i wersję w `Porty.zabronione()`, która przy użyciu
zgłasza błąd programu. Implementację składa `porty_z_configu`, atrapę daje `tests/atrapy/porty.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum, auto
from pathlib import Path
from typing import Never, Protocol

from eliczydlo.silnik.pliki import Plik


@dataclass(frozen=True, slots=True)
class CelKopii:
    """Cel wysyłki kopii z `[[backup.cele]]` w configu."""

    nazwa: str
    sciezka: str
    szyfrowanie_wymagane: bool


class BladKopii(OSError):
    """Błąd wysyłki kopii z powodem dla użytkownika.

    `kod` mówi, którego przypadku dotyczy (brak programu, czas, niezgodność, cel bez crypt). `komunikat`
    nie zawiera haseł ani treści configu rclone.
    """

    def __init__(self, kod: str, komunikat: str) -> None:
        super().__init__(komunikat)
        self.kod = kod


class PortKopiiZdalnej(Protocol):
    """Kopiuje katalog do celu, a potem sprawdza zgodność kopii.

    Błąd kopiowania albo sprawdzenia to `OSError` z powodem. Błąd programu zostaje `ValueError`.
    """

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        """Wysyła `lokalny` do `zdalny` w celu. `tylko` ogranicza wysyłkę do jednego pliku z katalogu."""


class PortNbp(Protocol):
    """Tabela A kursów średnich NBP za dzień. `None` znaczy HTTP 404, czyli tego dnia NBP nie ogłosił tabeli.

    Błąd sieci to `Odmowa("rdzen.nbp_nie_odpowiada")`, a nie `None`, bo brak tabeli i brak odpowiedzi to dwie różne sprawy.
    """

    def tabela_a(self, dzien: date) -> bytes | None:
        """Surowa odpowiedź NBP za `dzien` albo `None`, gdy tabeli tego dnia nie ma."""


class StanEDeklaracji(Enum):
    PRZYJETE = auto()
    ODRZUCONE = auto()
    W_TOKU = auto()
    NIEZNANE = auto()
    NIEDOSZLA = auto()


class Srodowisko(Enum):
    TEST = auto()
    PRODUKCJA = auto()


@dataclass(frozen=True, slots=True, repr=False)
class DaneAutoryzujace:
    """Dane osoby i przychód, którymi bramka łączy zeznanie z podatnikiem. Repr je maskuje, bo to dane osobowe."""

    typ_identyfikatora: str
    identyfikator: str
    imie: str
    nazwisko: str
    data_urodzenia: date
    przychod: Decimal

    def __repr__(self) -> str:
        return "DaneAutoryzujace(***)"


@dataclass(frozen=True, slots=True)
class PrzesylkaEDeklaracji:
    """Zeznanie bez danych autoryzujących. Klient dokłada je w pamięci tuż przed wysyłką."""

    plik: Plik
    dane: DaneAutoryzujace
    srodowisko: Srodowisko


@dataclass(frozen=True, slots=True)
class OdpowiedzEDeklaracji:
    """Wynik wysyłki albo odpytania. `opis` niesie typ błędu albo treść z bramki, nigdy treści żądania."""

    stan: StanEDeklaracji
    numer: str | None
    kod: int | None
    opis: str
    upo: Plik | None


class BramkaEDeklaracji(Protocol):
    def wyslij(self, p: PrzesylkaEDeklaracji) -> OdpowiedzEDeklaracji:
        """Jeden POST `sendUnsignDocument`, bez odpytywania."""

    def stan(self, numer: str, srodowisko: Srodowisko) -> OdpowiedzEDeklaracji:
        """Jedno `requestUPO` dla numeru referencyjnego."""

    def czekaj(self, sekundy: float) -> None:
        """Czeka przed kolejnym odpytaniem. Atrapa nie czeka."""


@dataclass(frozen=True, slots=True)
class Wydanie:
    """Najnowsze wydanie z repozytorium: numer tak, jak go podaje repozytorium, i adres strony wydania."""

    numer: str
    adres: str


class SrodowiskoRegon(Enum):
    PRAWDZIWE = "prawdziwe"
    PROBNE = "probne"


@dataclass(frozen=True, slots=True)
class OdpowiedzRegon:
    """Wynik szukania w REGON. Brak podmiotu to `znaleziony=False`, a nie odmowa."""

    znaleziony: bool
    nazwa: str | None
    adres: str | None
    regon: str | None
    zakonczona: date | None


class PortRegon(Protocol):
    """Dane podmiotu z rejestru REGON po NIP-ie. Nic nie zapisuje.

    Awarię sieci, odrzucony klucz i błąd usługi zgłasza implementacja jako `Odmowa`, bo tylko ona wie, co się stało.
    """

    def szukaj_po_nip(self, nip: str, srodowisko: SrodowiskoRegon) -> OdpowiedzRegon:
        """Jedno szukanie po NIP-ie w wybranym środowisku."""


class PortWydan(Protocol):
    """Najnowsze wydanie programu z repozytorium.

    Awarię sieci i odpowiedź bez czytelnego wydania zgłasza implementacja jako `Odmowa`. Tylko ona wie,
    czy błąd był po stronie sieci, czy po stronie odpowiedzi, więc to ona wybiera kod odmowy.
    """

    def najnowsze(self) -> Wydanie:
        """Jedno zapytanie o najnowsze wydanie. Nic nie zapisuje."""


@dataclass(frozen=True, slots=True)
class OdpowiedzWykazu:
    """Dane podmiotu z wykazu podatników VAT na dzień. Brak podmiotu to `znaleziono=False` i `czynny=False`."""

    znaleziono: bool
    czynny: bool | None
    nazwa: str | None
    adres: str | None
    rachunki: tuple[str, ...]
    id_zapytania: str | None
    chwila: str | None


@dataclass(frozen=True, slots=True)
class OdpowiedzRachunku:
    """Czy rachunek jest przypisany podmiotowi w wykazie na dzień zapytania."""

    przypisany: bool
    id_zapytania: str | None
    chwila: str | None


@dataclass(frozen=True, slots=True)
class OdpowiedzVies:
    """Wynik VIES dla numeru VAT UE. Odmowa usługi to `BladPortu`, a nie `wazny=False`."""

    wazny: bool
    nazwa: str | None
    adres: str | None
    id_zapytania: str | None


class BladPortu(Exception):
    """Zapytanie do wykazu albo VIES się nie udało. Tekst trafia do kolumny błędu, więc nie zawiera danych logowania."""


class PortWykazVat(Protocol):
    """Wykaz podatników VAT: dane podmiotu i przypisanie rachunku na dzień. Nic nie zapisuje.

    Awarię sieci i odpowiedź bez czytelnych danych zgłasza implementacja jako `BladPortu`.
    """

    def podmiot(self, nip: str, dzien: date) -> OdpowiedzWykazu:
        """Jedno zapytanie o podmiot na dzień."""

    def rachunek(self, nip: str, numer: str, dzien: date) -> OdpowiedzRachunku:
        """Jedno zapytanie o przypisanie rachunku do podmiotu na dzień."""


class PortVies(Protocol):
    """Sprawdzenie numeru VAT UE w VIES. Nic nie zapisuje; awarię zgłasza implementacja jako `BladPortu`."""

    def sprawdz(self, kraj: str, numer: str, nip_pytajacego: str) -> OdpowiedzVies:
        """Jedno zapytanie. `numer` to część bez kodu kraju, a `nip_pytajacego` to NIP firmy."""


@dataclass(frozen=True, slots=True)
class Porty:
    kopia_zdalna: PortKopiiZdalnej
    # Bez jawnego portu sieć kursów jest zabroniona, więc zapomniane podanie portu to błąd programu, a nie połączenie.
    nbp: PortNbp = field(default_factory=lambda: _NbpZabroniony(), kw_only=True)
    # Bez jawnego portu wysyłka do bramki jest zabroniona, więc klient zapomniany przy składaniu portów to błąd programu.
    bramka_edeklaracje: BramkaEDeklaracji = field(default_factory=lambda: _BramkaEDeklaracjiZabroniona(), kw_only=True)
    # Ten sam zakaz co przy kursach: zapomniany port wydań nie może po cichu połączyć się z siecią.
    wydania: PortWydan = field(default_factory=lambda: _WydaniaZabroniony(), kw_only=True)
    # Ten sam zakaz: zapomniany port rejestru nie może po cichu wysłać NIP-u do sieci.
    regon: PortRegon = field(default_factory=lambda: _RegonZabroniony(), kw_only=True)
    # Ten sam zakaz: zapomniany port wykazu nie może po cichu wysłać NIP-u kontrahenta do sieci.
    wykaz_vat: PortWykazVat = field(default_factory=lambda: _WykazVatZabroniony(), kw_only=True)
    vies: PortVies = field(default_factory=lambda: _ViesZabroniony(), kw_only=True)

    @staticmethod
    def zabronione() -> Porty:
        return _PortyZabronione(
            kopia_zdalna=_KopiaZdalnaZabroniona(),
            nbp=_NbpZabroniony(),
            bramka_edeklaracje=_BramkaEDeklaracjiZabroniona(),
            wydania=_WydaniaZabroniony(),
            regon=_RegonZabroniony(),
            wykaz_vat=_WykazVatZabroniony(),
            vies=_ViesZabroniony(),
        )


class _PortyZabronione(Porty):
    __slots__ = ()

    def __getattr__(self, nazwa: str) -> Never:
        raise ValueError(f"port `{nazwa}` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _NbpZabroniony:
    __slots__ = ()

    def tabela_a(self, dzien: date) -> bytes | None:
        raise ValueError("port `nbp` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _RegonZabroniony:
    __slots__ = ()

    def szukaj_po_nip(self, nip: str, srodowisko: SrodowiskoRegon) -> OdpowiedzRegon:
        raise ValueError("port `regon` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _WykazVatZabroniony:
    __slots__ = ()

    def podmiot(self, nip: str, dzien: date) -> OdpowiedzWykazu:
        raise ValueError("port `wykaz_vat` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")

    def rachunek(self, nip: str, numer: str, dzien: date) -> OdpowiedzRachunku:
        raise ValueError("port `wykaz_vat` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _ViesZabroniony:
    __slots__ = ()

    def sprawdz(self, kraj: str, numer: str, nip_pytajacego: str) -> OdpowiedzVies:
        raise ValueError("port `vies` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _WydaniaZabroniony:
    __slots__ = ()

    def najnowsze(self) -> Wydanie:
        raise ValueError("port `wydania` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _KopiaZdalnaZabroniona:
    __slots__ = ()

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        raise ValueError("port `kopia_zdalna` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")


class _BramkaEDeklaracjiZabroniona:
    __slots__ = ()

    def wyslij(self, p: PrzesylkaEDeklaracji) -> OdpowiedzEDeklaracji:
        raise ValueError("port `bramka_edeklaracje` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")

    def stan(self, numer: str, srodowisko: Srodowisko) -> OdpowiedzEDeklaracji:
        raise ValueError("port `bramka_edeklaracje` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")

    def czekaj(self, sekundy: float) -> None:
        raise ValueError("port `bramka_edeklaracje` użyty w miejscu, gdzie sieć jest zabroniona; to błąd programu")
