"""Przepisy ulgi B+R do testów: mnożniki i limit z art. 26e ust. 3c i 7 PIT.

Wartości są z tekstu DU/1991/350 (t.j. 2026 poz. 592), a daty początku z przepisów zmieniających. Obcy klucz daje odmowę
braku wartości, jak w pozostałych przepisach testowych.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc

_PODSTAWA_MNOZNIK = (Podstawa("DU/1991/350", "art. 26e ust. 7"),)
_PODSTAWA_LIMIT = (Podstawa("DU/1991/350", "art. 26e ust. 3c"),)

_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "pit.br_limit_podstawowy": (
        Wartosc(
            "pit.br_limit_podstawowy",
            "Mnożnik odliczenia kosztów B+R, podstawowy",
            Decimal("1"),
            Jednostka.ULAMEK,
            Okno(date(2018, 1, 1), None),
            _PODSTAWA_MNOZNIK,
        ),
    ),
    "pit.br_limit_podwyzszony": (
        Wartosc(
            "pit.br_limit_podwyzszony",
            "Mnożnik odliczenia kosztów B+R, podwyższony",
            Decimal("2"),
            Jednostka.ULAMEK,
            Okno(date(2022, 1, 1), None),
            _PODSTAWA_MNOZNIK,
        ),
    ),
    "pit.br_limit_cbr": (
        Wartosc(
            "pit.br_limit_cbr",
            "Limit kosztów budynków i usług centrum B+R w procencie przychodu",
            Decimal("0.10"),
            Jednostka.ULAMEK,
            Okno(date(2018, 1, 1), None),
            _PODSTAWA_LIMIT,
        ),
    ),
}


class PrzepisyBr:
    """Protokół `Przepisy` tylko dla kluczy ulgi B+R używanych przez regułę kosztów kwalifikowanych."""

    stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in _WARTOSCI.get(klucz, ()):
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez regułę ulgi B+R w tym teście.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez regułę ulgi B+R w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez regułę ulgi B+R w tym teście.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez regułę ulgi B+R w tym teście.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez regułę ulgi B+R w tym teście.")
