"""Atrapy portów dla testów: bez sieci i bez dysku poza katalogiem testu.

Atrapa kopii zdalnej zapisuje wywołania i niczego nie wysyła. Zgłasza `blad`, gdy test
chce sprawdzić drogę błędu wysyłki. Podmiana przez nazwę działa tylko dla istniejących portów.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import (
    BladPortu,
    BramkaEDeklaracji,
    CelKopii,
    OdpowiedzEDeklaracji,
    OdpowiedzRachunku,
    OdpowiedzVies,
    OdpowiedzWykazu,
    PortKopiiZdalnej,
    OdpowiedzRegon,
    PortNbp,
    PortRegon,
    PortVies,
    PortWydan,
    PortWykazVat,
    PrzesylkaEDeklaracji,
    Porty,
    Srodowisko,
    SrodowiskoRegon,
    Wydanie,
)


@dataclass(frozen=True, slots=True)
class WywolanieKopii:
    cel: CelKopii
    lokalny: Path
    zdalny: str
    limit_s: int
    tylko: str | None


@dataclass
class AtrapaKopiiZdalnej:
    wywolania: list[WywolanieKopii] = field(default_factory=list)
    blad: OSError | None = None

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        self.wywolania.append(WywolanieKopii(cel=cel, lokalny=lokalny, zdalny=zdalny, limit_s=limit_s, tylko=tylko))
        if self.blad is not None:
            raise self.blad


@dataclass
class AtrapaNbp:
    """Tabele A według dnia. Dzień bez wpisu to 404, czyli brak tabeli. `blad` zastępuje każdą odpowiedź."""

    tabele: dict[date, bytes] = field(default_factory=dict)
    zapytania: list[date] = field(default_factory=list)
    blad: Odmowa | None = None

    def tabela_a(self, dzien: date) -> bytes | None:
        self.zapytania.append(dzien)
        if self.blad is not None:
            raise self.blad
        return self.tabele.get(dzien)


@dataclass
class AtrapaBramkiEDeklaracji:
    """Zapisuje wysyłki i odpytania, a oddaje zadaną odpowiedź. `czekaj` zapisuje czas i nie czeka.

    Bez zadanej odpowiedzi użycie to błąd testu, a nie udana wysyłka.
    """

    odpowiedz: OdpowiedzEDeklaracji | None = None
    wysylki: list[PrzesylkaEDeklaracji] = field(default_factory=list)
    odpytania: list[tuple[str, Srodowisko]] = field(default_factory=list)
    czekania: list[float] = field(default_factory=list)

    def wyslij(self, p: PrzesylkaEDeklaracji) -> OdpowiedzEDeklaracji:
        self.wysylki.append(p)
        return self._zadana()

    def stan(self, numer: str, srodowisko: Srodowisko) -> OdpowiedzEDeklaracji:
        self.odpytania.append((numer, srodowisko))
        return self._zadana()

    def czekaj(self, sekundy: float) -> None:
        self.czekania.append(sekundy)

    def _zadana(self) -> OdpowiedzEDeklaracji:
        if self.odpowiedz is None:
            raise ValueError("atrapa bramki e-Deklaracji nie ma zadanej odpowiedzi; to błąd testu")
        return self.odpowiedz


@dataclass
class AtrapaRegon:
    """Oddaje `odpowiedz` bez sieci i zapisuje każde szukanie. `blad` zgłasza zamiast odpowiedzi, jak port przy awarii.

    Bez `odpowiedz` i bez `blad` użycie to błąd testu, bo test nie podał, co ma odpowiedzieć.
    """

    odpowiedz: OdpowiedzRegon | None = None
    blad: Odmowa | None = None
    szukania: list[tuple[str, SrodowiskoRegon]] = field(default_factory=list)

    def szukaj_po_nip(self, nip: str, srodowisko: SrodowiskoRegon) -> OdpowiedzRegon:
        self.szukania.append((nip, srodowisko))
        if self.blad is not None:
            raise self.blad
        if self.odpowiedz is None:
            raise ValueError("atrapa rejestru REGON bez odpowiedzi to błąd testu")
        return self.odpowiedz


@dataclass
class AtrapaWydan:
    """Oddaje `wydanie` bez sieci. `blad` zgłasza zamiast odpowiedzi, jak port przy awarii.

    Bez `wydanie` i bez `blad` użycie to błąd testu, bo test nie podał, co ma odpowiedzieć.
    """

    wydanie: Wydanie | None = None
    blad: Odmowa | None = None

    def najnowsze(self) -> Wydanie:
        if self.blad is not None:
            raise self.blad
        if self.wydanie is None:
            raise ValueError("atrapa wydania bez odpowiedzi to błąd testu")
        return self.wydanie


@dataclass
class AtrapaWykazVat:
    """Oddaje kolejne odpowiedzi bez sieci i zapisuje każde zapytanie. Wpis `BladPortu` zgłasza zamiast odpowiedzi.

    Pusta kolejka to błąd testu, bo test nie podał, co ma odpowiedzieć.
    """

    podmioty: list[OdpowiedzWykazu | BladPortu] = field(default_factory=list)
    rachunki: list[OdpowiedzRachunku | BladPortu] = field(default_factory=list)
    zapytania_podmiotu: list[tuple[str, date]] = field(default_factory=list)
    zapytania_rachunku: list[tuple[str, str, date]] = field(default_factory=list)

    def podmiot(self, nip: str, dzien: date) -> OdpowiedzWykazu:
        self.zapytania_podmiotu.append((nip, dzien))
        return _nastepna(self.podmioty, "wykaz_vat.podmiot")

    def rachunek(self, nip: str, numer: str, dzien: date) -> OdpowiedzRachunku:
        self.zapytania_rachunku.append((nip, numer, dzien))
        return _nastepna(self.rachunki, "wykaz_vat.rachunek")


@dataclass
class AtrapaVies:
    """Oddaje kolejne odpowiedzi VIES bez sieci i zapisuje każde zapytanie.

    Wpis `BladPortu` zgłasza zamiast odpowiedzi.

    Pusta kolejka to błąd testu, bo test nie podał, co ma odpowiedzieć.
    """

    odpowiedzi: list[OdpowiedzVies | BladPortu] = field(default_factory=list)
    zapytania: list[tuple[str, str, str]] = field(default_factory=list)

    def sprawdz(self, kraj: str, numer: str, nip_pytajacego: str) -> OdpowiedzVies:
        self.zapytania.append((kraj, numer, nip_pytajacego))
        return _nastepna(self.odpowiedzi, "vies")


def _nastepna[T](kolejka: list[T | BladPortu], port: str) -> T:
    if not kolejka:
        raise ValueError(f"atrapa portu `{port}` bez zadanej odpowiedzi to błąd testu")
    wpis = kolejka.pop(0)
    if isinstance(wpis, BladPortu):
        raise wpis
    return wpis


def atrapy_portow(
    *,
    kopia_zdalna: PortKopiiZdalnej | None = None,
    nbp: PortNbp | None = None,
    bramka_edeklaracje: BramkaEDeklaracji | None = None,
    wydania: PortWydan | None = None,
    regon: PortRegon | None = None,
    wykaz_vat: PortWykazVat | None = None,
    vies: PortVies | None = None,
    **podmiany: object,
) -> Porty:
    if podmiany:
        raise TypeError(f"Porty nie mają pola: {', '.join(sorted(podmiany))}")
    return Porty(
        kopia_zdalna=AtrapaKopiiZdalnej() if kopia_zdalna is None else kopia_zdalna,
        nbp=AtrapaNbp() if nbp is None else nbp,
        bramka_edeklaracje=AtrapaBramkiEDeklaracji() if bramka_edeklaracje is None else bramka_edeklaracje,
        wydania=AtrapaWydan() if wydania is None else wydania,
        regon=AtrapaRegon() if regon is None else regon,
        wykaz_vat=AtrapaWykazVat() if wykaz_vat is None else wykaz_vat,
        vies=AtrapaVies() if vies is None else vies,
    )
