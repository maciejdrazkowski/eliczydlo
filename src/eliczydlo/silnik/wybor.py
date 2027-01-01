"""Tabela wyboru: która reguła albo brak reguły obowiązuje dla cech firmy w danym dniu."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from typing import TYPE_CHECKING, assert_never

from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, dzien_po
from eliczydlo.silnik.podstawa import Podstawa

if TYPE_CHECKING:
    from eliczydlo.silnik.rachunek import Rachunek
    from eliczydlo.silnik.slad import Obliczenie

type Regula[D] = Callable[[Rachunek, D], Obliczenie]


class Stan(Enum):
    LICZY = auto()
    NIE_DOTYCZY = auto()
    NIEOBSLUGIWANE = auto()


class Podmiot(Enum):
    FIRMA = auto()
    WSPOLNIK = auto()


@dataclass(frozen=True, slots=True)
class Gdy:
    # Pusta krotka oznacza dowolną wartość tego wymiaru.
    forma: tuple[Forma, ...] = ()
    ksiega: tuple[Ksiega, ...] = ()
    opodatkowanie: tuple[Opodatkowanie, ...] = ()
    vat: tuple[StatusVat, ...] = ()

    def pasuje(self, cechy: Cechy) -> bool:
        return (
            (not self.forma or cechy.forma in self.forma)
            and (not self.ksiega or cechy.ksiega in self.ksiega)
            and (not self.opodatkowanie or cechy.opodatkowanie in self.opodatkowanie)
            and (not self.vat or cechy.vat in self.vat)
        )


@dataclass(frozen=True, slots=True)
class Wiersz[D]:
    gdy: Gdy
    regula: Regula[D]
    okno: Okno


@dataclass(frozen=True, slots=True)
class Brak:
    gdy: Gdy
    stan: Stan
    kod: str
    komunikat: str
    co_dalej: str
    okno: Okno
    przepisy: tuple[Podstawa, ...] = ()


@dataclass(frozen=True, slots=True)
class Dostepnosc:
    stan: Stan
    odmowa: OpisOdmowy | None


def _zbior(podmiot: Podmiot) -> tuple[Cechy, ...]:
    match podmiot:
        case Podmiot.FIRMA:
            return DOPUSZCZALNE
        case Podmiot.WSPOLNIK:
            return DOPUSZCZALNE_WSPOLNIKA
        case _:
            assert_never(podmiot)


def _opis(cechy: Cechy) -> str:
    return f"{cechy.forma.name}, {cechy.ksiega.name}, {cechy.opodatkowanie.name}, {cechy.vat.name}"


@dataclass(frozen=True, slots=True)
class Wybor[D]:
    klucz: str
    od: date
    wiersze: tuple[Wiersz[D] | Brak, ...]
    dotyczy: tuple[Podmiot, ...] = (Podmiot.FIRMA,)

    def __post_init__(self) -> None:
        for podmiot in self.dotyczy:
            for cechy in _zbior(podmiot):
                self._sprawdz(cechy)

    def dostepnosc(self, cechy: Cechy, dzien: date) -> Dostepnosc:
        if dzien < self.od:
            raise Odmowa(
                "przepisy.brak_reguly",
                f"Nie znamy przepisu na dzień {dzien:%d.%m.%Y}, tabela {self.klucz} zaczyna się {self.od:%d.%m.%Y}.",
                f"Wybierz dzień od {self.od:%d.%m.%Y} albo uzupełnij przepis o wcześniejszy stan prawny.",
            )
        for wiersz in self.wiersze:
            if wiersz.gdy.pasuje(cechy) and wiersz.okno.zawiera(dzien):
                if isinstance(wiersz, Brak):
                    return Dostepnosc(
                        wiersz.stan,
                        OpisOdmowy(
                            kod=wiersz.kod,
                            komunikat=wiersz.komunikat,
                            co_dalej=wiersz.co_dalej,
                            pole=None,
                            przepisy=wiersz.przepisy,
                        ),
                    )
                return Dostepnosc(Stan.LICZY, None)
        raise ValueError(
            f"Tabela {self.klucz} nie ma wiersza dla cech {_opis(cechy)} dnia {dzien:%d.%m.%Y}"
        )

    def _sprawdz(self, cechy: Cechy) -> None:
        # Wynik tabeli zmienia się tylko na granicach: w `od`, w początku okna i dzień po końcu okna.
        # Między nimi liczba pasujących wierszy jest stała, więc sprawdzenie tych dni obejmuje cały zakres.
        for wiersz in self.wiersze:
            if wiersz.okno.od < self.od and wiersz.gdy.pasuje(cechy):
                raise ValueError(
                    f"Tabela {self.klucz} dla cech {_opis(cechy)}: okno od {wiersz.okno.od:%d.%m.%Y} "
                    f"zaczyna się przed {self.od:%d.%m.%Y}"
                )
        for dzien in self._granice():
            pasujace = sum(1 for wiersz in self.wiersze if wiersz.gdy.pasuje(cechy) and wiersz.okno.zawiera(dzien))
            if pasujace == 0:
                raise ValueError(
                    f"Tabela {self.klucz}: dziura, żaden wiersz nie pasuje do cech {_opis(cechy)} "
                    f"dnia {dzien:%d.%m.%Y}"
                )
            if pasujace > 1:
                raise ValueError(
                    f"Tabela {self.klucz}: {pasujace} wierszy pasuje do cech {_opis(cechy)} dnia {dzien:%d.%m.%Y}"
                )

    def _granice(self) -> tuple[date, ...]:
        granice = {self.od}
        for wiersz in self.wiersze:
            granice.add(wiersz.okno.od)
            if wiersz.okno.do is not None:
                granice.add(dzien_po(wiersz.okno.do))
        return tuple(sorted(dzien for dzien in granice if dzien >= self.od))
