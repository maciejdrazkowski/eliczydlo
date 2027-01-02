"""Polecenia i wynik kart sprawdzających ryczałtu.

Polecenie to dane reguły z polem dnia tam, gdzie reguła go nie ma. Wspólnik jest tam, gdzie reguła wzoru A albo B
dostaje cechy wspólnika, a nie firmy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_oswiadczenia import RodzajOswiadczenia
from eliczydlo.moduly.ryczalt.dane_prawo import Przyczyna
from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika


@dataclass(frozen=True, slots=True)
class PozycjaKarty:
    nazwa: str
    wartosc: str


@dataclass(frozen=True, slots=True)
class KartaWyniku:
    zdanie: str
    pozycje: tuple[PozycjaKarty, ...]
    zastrzezenie: str

    @property
    def ustalenia(self) -> str:
        # Strona pokazuje kartę przez pola, a listy pozycji nie ma kolumny, więc każda pozycja idzie w jednym wierszu.
        return "\n".join(f"{pozycja.nazwa}: {pozycja.wartosc}" for pozycja in self.pozycje)


@dataclass(frozen=True, slots=True)
class SprawdzPrawo:
    rok: int
    # Brak wspólnika to cechy firmy. Wskazany wspólnik daje cechy jego udziału w spółce cywilnej.
    wspolnik_id: str | None
    rozpoczyna: bool
    karta_teraz: bool
    karta_rok_wczesniej: bool
    pierwszy_przychod: date | None
    przychod_samodzielny: Decimal | None
    przychod_spolki: Decimal | None


@dataclass(frozen=True, slots=True)
class SprawdzUtrate:
    przyczyna: Przyczyna
    dzien: date
    byla_rok_wczesniej: bool | None
    tylko_energia_oze: bool | None
    malzonek_na_skali: bool | None
    czynnosci_ze_stosunku_pracy: bool | None


@dataclass(frozen=True, slots=True)
class SprawdzOswiadczenie:
    wspolnik_id: str | None
    rodzaj: RodzajOswiadczenia
    # Dzień, na który liczy się termin: pierwszy przychód w roku albo dla małżonków z najmu.
    pierwszy_przychod: date
    zlozono: date | None
    rozpoczyna: bool


@dataclass(frozen=True, slots=True)
class SprawdzZbycie:
    dzien: date
    rodzaj: RodzajSkladnika
    grupa: GrupaSkladnika
    przychod: Decimal
    wartosc_poczatkowa: Decimal | None
    wycofano: date | None
    nabyto: date | None


@dataclass(frozen=True, slots=True)
class PunktPrzychodu:
    punkt: Punkt


@dataclass(frozen=True, slots=True)
class SprawdzStawkeZastepcza:
    wspolnik_id: str | None
    dzien: date
    punkty: tuple[PunktPrzychodu, ...]
    ewidencja_dla_kazdego_rodzaju: bool | None


@dataclass(frozen=True, slots=True)
class SprawdzWolnyZawod:
    wspolnik_id: str | None
    dzien: date
    zawod: str
    zatrudnia_do_istoty_zawodu: bool | None


@dataclass(frozen=True, slots=True)
class SprawdzZwolnienie:
    wspolnik_id: str | None
    dzien: date
    kod: str
    przychod: Decimal


@dataclass(frozen=True, slots=True)
class SprawdzRzetelnosc:
    dzien: date
    bledne_wpisy: Decimal
