"""Przepisy do testów ulg: wartości z przykładów N11-1-2, dane fikcyjne poza liczbami z przepisów.

Klucze odsetek idą do `PrzepisyOdsetek`. Brak wartości w zakresie to odmowa, jak w prawdziwym odczycie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.przepisy.terminy import Przesuniecie, policz, przesun, wzor_z_danych
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from tests.moduly.ordynacja.przepisy_odsetki import PrzepisyOdsetek

_BRAK = Podstawa("DU/1997/926", "art. 56b pkt 2")

_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "rdzen.minimalne_wynagrodzenie": (
        Wartosc(
            "rdzen.minimalne_wynagrodzenie", "Minimalne wynagrodzenie", Decimal(4666), Jednostka.ZL,
            Okno(date(2025, 1, 1), date(2025, 12, 31)), (_BRAK,),
        ),
        Wartosc(
            "rdzen.minimalne_wynagrodzenie", "Minimalne wynagrodzenie", Decimal(4806), Jednostka.ZL,
            Okno(date(2026, 1, 1), date(2026, 12, 31)), (_BRAK,),
        ),
        Wartosc(
            "rdzen.minimalne_wynagrodzenie", "Minimalne wynagrodzenie", Decimal(4950), Jednostka.ZL,
            Okno(date(2027, 1, 1), None), (_BRAK,),
        ),
    ),
    "ordynacja.podwyzszona_udzial_kwoty": (
        Wartosc(
            "ordynacja.podwyzszona_udzial_kwoty", "Udział kwoty należnej w progu", Decimal("0.25"), Jednostka.ULAMEK,
            Okno(date(2024, 12, 17), None), (_BRAK,),
        ),
    ),
    "ordynacja.podwyzszona_krotnosc_placy": (
        Wartosc(
            "ordynacja.podwyzszona_krotnosc_placy", "Krotność płacy minimalnej w progu", Decimal(5), Jednostka.SZTUKI,
            Okno(date(2024, 12, 17), None), (_BRAK,),
        ),
    ),
    "ordynacja.milczace_skutek": (
        Wartosc(
            "ordynacja.milczace_skutek", "Dni do skutku decyzji ostatecznej", Decimal(14), Jednostka.DNI,
            Okno(date(2027, 1, 1), None), (_BRAK,),
        ),
    ),
}

# Terminy: wzór, przesunięcie i okno wersji. Zdarzenie to dzień, od którego liczy się termin.
_TERMINY: dict[str, tuple[str, dict[str, object], Przesuniecie, Okno]] = {
    "ordynacja.obnizona_korekta": (
        "Ostatni dzień korekty ze stawką obniżoną",
        {"typ": "po_miesiacach", "liczba": 6},
        Przesuniecie.NASTEPNY_ROBOCZY,
        Okno(date(2024, 12, 17), None),
    ),
    "ordynacja.obnizona_zaplata": (
        "Ostatni dzień zapłaty przy stawce obniżonej",
        {"typ": "po_dniach", "liczba": 7},
        Przesuniecie.NASTEPNY_ROBOCZY,
        Okno(date(2024, 12, 17), None),
    ),
    "ordynacja.milczace_umorzenie": (
        "Koniec terminu na milczące załatwienie",
        {"typ": "po_dniach", "liczba": 60},
        Przesuniecie.NASTEPNY_ROBOCZY,
        Okno(date(2027, 1, 1), None),
    ),
}


class PrzepisyUlgi:
    """Protokół `Przepisy` dla ulg. Klucze odsetek idą do `PrzepisyOdsetek`, reszta jest tutaj."""

    stan_prawny = date(2026, 12, 31)

    def __init__(self) -> None:
        self._odsetki = PrzepisyOdsetek()

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz not in _WARTOSCI:
            return self._odsetki.wartosc(klucz, dzien)
        for wartosc in _WARTOSCI[klucz]:
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        return self._odsetki.wartosci(klucz, okres)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        nazwa, wzor, przesuniecie, okno = _TERMINY[klucz]
        dzien_wersji = zdarzenie if wersja_na is None else wersja_na
        if not okno.zawiera(dzien_wersji):
            raise Odmowa("przepisy.brak_wartosci", f"Nie znamy terminu {klucz} na {dzien_wersji}.", "Sprawdź stan prawny.")
        ustawowy = policz(wzor_z_danych(wzor), zdarzenie)
        return Termin(
            klucz=klucz,
            nazwa=nazwa,
            najwczesniej=None,
            dzien_ustawowy=ustawowy,
            dzien=przesun(ustawowy, przesuniecie),
            podstawy=(),
        )

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        if klucz != "ordynacja.milczace_okres":
            raise KeyError(f"Stosowanie {klucz} nie jest w zbiorze testowym.")
        okno = Okno(date(2027, 1, 1), None)
        obowiazuje = okno.zawiera(dzien)
        return Stosowanie(
            klucz=klucz,
            nazwa="Nowe zasady milczącego załatwienia",
            obowiazuje=obowiazuje,
            okno=okno if obowiazuje else None,
            podstawy=(),
        )

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez reguły ulg.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienia nie są używane przez reguły ulg.")
