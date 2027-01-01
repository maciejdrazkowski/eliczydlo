"""Liczenie reguły: wybór wiersza dla cech i dnia, uruchomienie reguły i ślad także przy odmowie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import assert_never

from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from eliczydlo.silnik.wybor import Brak, Podmiot, Wiersz, Wybor


@dataclass(frozen=True, slots=True)
class Przebieg:
    wiersz: int | None
    kwoty: tuple[Kwota, ...]
    ustalenia: tuple[Ustalenie, ...]
    obliczenie: Obliczenie | None
    odmowa: OpisOdmowy | None


def policz[D](wybor: Wybor[D], dane: D, *, cechy: Cechy, na_dzien: date, przepisy: Przepisy) -> Obliczenie:
    """Wynik reguły. Odmowa z tabeli albo z reguły wychodzi jako wyjątek, a ślad sprzed niej jest w `przebieg`."""
    wynik = przebieg(wybor, dane, cechy=cechy, na_dzien=na_dzien, przepisy=przepisy)
    if wynik.odmowa is not None:
        o = wynik.odmowa
        raise Odmowa(kod=o.kod, komunikat=o.komunikat, co_dalej=o.co_dalej, pole=o.pole, przepisy=o.przepisy)
    if wynik.obliczenie is None:
        raise ValueError(f"Tabela {wybor.klucz} nie zwróciła ani wyniku, ani odmowy.")
    return wynik.obliczenie


def przebieg[D](wybor: Wybor[D], dane: D, *, cechy: Cechy, na_dzien: date, przepisy: Przepisy) -> Przebieg:
    """Liczy regułę i oddaje ślad, także gdy reguła odmawia. Odmowa wraca w polu `odmowa`, nie jako wyjątek."""
    _sprawdz_dotyczy(wybor, cechy)
    try:
        indeks, wiersz = _wybrany(wybor, cechy, na_dzien)
    except Odmowa as odmowa:
        return Przebieg(None, (), (), None, odmowa.opis())
    if isinstance(wiersz, Brak):
        return Przebieg(indeks + 1, (), (), None, _opis_braku(wiersz))
    rachunek = Rachunek(cechy, na_dzien, przepisy, f"{wybor.klucz}:{wiersz.regula.__name__}", policz)
    try:
        obliczenie = wiersz.regula(rachunek, dane)
    except Odmowa as odmowa:
        return Przebieg(indeks + 1, rachunek.kwoty, rachunek.ustalenia, None, odmowa.opis())
    return Przebieg(indeks + 1, rachunek.kwoty, rachunek.ustalenia, obliczenie, None)


def _wybrany[D](wybor: Wybor[D], cechy: Cechy, dzien: date) -> tuple[int, Wiersz[D] | Brak]:
    # Dostępność pilnuje dnia przed `od` i braku wiersza, więc tu tylko znajdujemy wiersz, który ją dał.
    wybor.dostepnosc(cechy, dzien)
    for indeks, wiersz in enumerate(wybor.wiersze):
        if wiersz.gdy.pasuje(cechy) and wiersz.okno.zawiera(dzien):
            return indeks, wiersz
    raise ValueError(f"Tabela {wybor.klucz} nie ma wiersza dla cech dnia {dzien}.")


def _sprawdz_dotyczy[D](wybor: Wybor[D], cechy: Cechy) -> None:
    if not any(cechy in _zbior(podmiot) for podmiot in wybor.dotyczy):
        raise ValueError(f"Cechy {cechy} spoza dotyczy tabeli {wybor.klucz}.")


def _zbior(podmiot: Podmiot) -> tuple[Cechy, ...]:
    match podmiot:
        case Podmiot.FIRMA: return DOPUSZCZALNE
        case Podmiot.WSPOLNIK: return DOPUSZCZALNE_WSPOLNIKA
        case _: assert_never(podmiot)


def _opis_braku(brak: Brak) -> OpisOdmowy:
    return OpisOdmowy(kod=brak.kod, komunikat=brak.komunikat, co_dalej=brak.co_dalej, pole=None, przepisy=brak.przepisy)
